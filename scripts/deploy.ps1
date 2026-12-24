<#
.SYNOPSIS
    Package Lambda artifacts and deploy 100% of the CSV Data Quality Pipeline via AWS CloudFormation.
.EXAMPLE
    .\scripts\deploy.ps1 -AlertEmail "your-email@example.com"
    .\scripts\deploy.ps1 -SkipLayer
#>

param(
    [string]$AlertEmail = "",
    [string]$StackName = "csv-quality-pipeline",
    [string]$Region = "us-east-1",
    [switch]$SkipLayer
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$env:AWS_PAGER = ""

if ($Region -notin @("us-east-1", "us-west-2")) {
    throw "Region '$Region' violates AWS Academy Learner Lab rules. Use 'us-east-1' or 'us-west-2'."
}

function Invoke-Checked {
    param([scriptblock]$Command, [string]$StepName)
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Step failed ($StepName) with exit code $LASTEXITCODE."
    }
}

function Resolve-PythonExe {
    foreach ($candidate in @("python", "py", "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
        if (Test-Path $candidate) { return $candidate }
    }
    throw "Python 3.11+ not found in PATH."
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $RepoRoot

try {
    Write-Host "========================================================================"
    Write-Host "DEPLOY CSV QUALITY PIPELINE (CloudFormation IaC) | $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    Write-Host "========================================================================"

    # 1. Verify AWS Learner Lab session & LabRole
    $AccountId = aws sts get-caller-identity --query "Account" --output text
    if ($LASTEXITCODE -ne 0 -or -not $AccountId) {
        throw "AWS credentials missing or expired. Refresh ~/.aws/credentials from AWS Learner Lab."
    }
    $LabRoleArn = aws iam get-role --role-name LabRole --query "Role.Arn" --output text
    if ($LASTEXITCODE -ne 0 -or -not $LabRoleArn) {
        throw "LabRole not found in account $AccountId."
    }
    Write-Host "[1/6] Verified AWS Account: $AccountId | Region: $Region | Role: $LabRoleArn"

    # 2. Build POSIX-safe Lambda ZIPs & Pydantic v2 Layer
    $PythonExe = Resolve-PythonExe
    Write-Host "[2/6] Packaging Lambda ZIPs and Pydantic v2 Layer via scripts/package.py..."
    if ($SkipLayer -and (Test-Path ".build\dist\pydantic_layer.zip")) {
        Invoke-Checked { & $PythonExe scripts/package.py --skip-layer } "package.py --skip-layer"
    } else {
        Invoke-Checked { & $PythonExe scripts/package.py } "package.py"
    }

    # 3. Ensure private tagged artifacts bucket exists for CloudFormation S3 references
    $ArtifactsBucket = "csv-val-artifacts-$AccountId-$Region"
    $ReleasePrefix = "releases/$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Write-Host "[3/6] Preparing artifacts bucket: s3://$ArtifactsBucket/$ReleasePrefix/"

    $bucketExists = $true
    aws s3api head-bucket --bucket $ArtifactsBucket --region $Region 2>$null
    if ($LASTEXITCODE -ne 0) { $bucketExists = $false }

    if (-not $bucketExists) {
        if ($Region -eq "us-east-1") {
            Invoke-Checked { aws s3api create-bucket --bucket $ArtifactsBucket --region $Region | Out-Null } "create artifacts bucket"
        } else {
            Invoke-Checked { aws s3api create-bucket --bucket $ArtifactsBucket --region $Region --create-bucket-configuration "LocationConstraint=$Region" | Out-Null } "create artifacts bucket"
        }
    }

    Invoke-Checked {
        aws s3api put-public-access-block --bucket $ArtifactsBucket --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
    } "block public access on artifacts bucket"

    New-Item -ItemType Directory -Force -Path ".build" | Out-Null
    $TagJsonPath = Join-Path $RepoRoot ".build\artifacts_tags.json"
    [System.IO.File]::WriteAllText(
        $TagJsonPath,
        '{"TagSet":[{"Key":"Project","Value":"csv-quality-pipeline"},{"Key":"Owner","Value":"24110107"},{"Key":"Course","Value":"CLCO332779"},{"Key":"Environment","Value":"dev"}]}'
    )
    Invoke-Checked { aws s3api put-bucket-tagging --bucket $ArtifactsBucket --tagging "file://.build/artifacts_tags.json" } "tag artifacts bucket"

    # 4. Upload packaged ZIPs + Step Functions ASL definition
    Write-Host "[4/6] Uploading Lambda ZIPs, Layer ZIP, and state_machine.asl.json..."
    $ArtifactsToUpload = @(
        @{ Local = ".build\dist\pydantic_layer.zip"; Name = "pydantic_layer.zip" },
        @{ Local = ".build\dist\validator.zip";      Name = "validator.zip" },
        @{ Local = ".build\dist\loader.zip";         Name = "loader.zip" },
        @{ Local = ".build\dist\trigger.zip";        Name = "trigger.zip" },
        @{ Local = "infra\state_machine.asl.json";   Name = "state_machine.asl.json" }
    )
    foreach ($item in $ArtifactsToUpload) {
        if (-not (Test-Path $item.Local)) { throw "Missing artifact: $($item.Local)" }
        Invoke-Checked {
            aws s3 cp $item.Local "s3://$ArtifactsBucket/$ReleasePrefix/$($item.Name)" --sse AES256 --region $Region
        } "upload $($item.Name)"
    }

    # 5. Validate CloudFormation template syntax
    Write-Host "[5/6] Validating CloudFormation template infra/template.yaml..."
    Invoke-Checked {
        aws cloudformation validate-template --template-body "file://infra/template.yaml" --region $Region --query "Description"
    } "validate-template"

    # 6. Deploy stack (NO IAM capabilities needed because LabRole is reused)
    Write-Host "[6/6] Deploying CloudFormation stack '$StackName'..."
    $ParamOverrides = @(
        "ArtifactsBucket=$ArtifactsBucket",
        "ArtifactsPrefix=$ReleasePrefix",
        "AlertEmail=$AlertEmail"
    )
    Invoke-Checked {
        aws cloudformation deploy `
            --template-file "infra/template.yaml" `
            --stack-name $StackName `
            --region $Region `
            --parameter-overrides $ParamOverrides `
            --tags Project=csv-quality-pipeline Owner=24110107 Course=CLCO332779 Environment=dev `
            --no-fail-on-empty-changeset
    } "cloudformation deploy"

    Write-Host "`n========================================================================"
    Write-Host "DEPLOYMENT COMPLETE — STACK OUTPUTS"
    Write-Host "========================================================================"
    aws cloudformation describe-stacks `
        --stack-name $StackName `
        --region $Region `
        --query "Stacks[0].Outputs[].{Key:OutputKey,Value:OutputValue}" `
        --output table

    if ($AlertEmail) {
        Write-Host "`n[ACTION REQUIRED] Open '$AlertEmail' and click 'Confirm subscription' on the AWS SNS email before uploading test CSV files." -ForegroundColor Yellow
    } else {
        Write-Host "`n[NOTE] Deployed without -AlertEmail. Re-run with -AlertEmail 'you@example.com' to subscribe email notifications." -ForegroundColor Yellow
    }
}
finally {
    Pop-Location
}
