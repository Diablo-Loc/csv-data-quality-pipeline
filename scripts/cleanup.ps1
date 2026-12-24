<#
.SYNOPSIS
    Empty project S3 buckets, delete the CloudFormation stack, remove artifacts bucket,
    and verify Remaining = 0 for all project resources (end-of-session Learner Lab cleanup).
.EXAMPLE
    .\scripts\cleanup.ps1
#>

param(
    [string]$StackName = "csv-quality-pipeline",
    [string]$Region = "us-east-1"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$env:AWS_PAGER = ""

if ($Region -notin @("us-east-1", "us-west-2")) {
    throw "Region '$Region' is not allowed in AWS Learner Lab."
}

function Clear-S3BucketIfExists {
    param([string]$BucketName, [string]$AwsRegion)
    aws s3api head-bucket --bucket $BucketName --region $AwsRegion 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Emptying S3 bucket: $BucketName ..."
        aws s3 rm "s3://$BucketName" --recursive --region $AwsRegion | Out-Null
    }
}

function Remove-S3BucketIfExists {
    param([string]$BucketName, [string]$AwsRegion)
    aws s3api head-bucket --bucket $BucketName --region $AwsRegion 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Removing bootstrap S3 bucket: $BucketName ..."
        aws s3 rb "s3://$BucketName" --force --region $AwsRegion | Out-Null
    }
}

$AccountId = aws sts get-caller-identity --query "Account" --output text
if ($LASTEXITCODE -ne 0 -or -not $AccountId) {
    throw "AWS credentials missing or expired. Refresh ~/.aws/credentials from AWS Learner Lab."
}

$InputBucket     = "csv-val-input-$AccountId-$Region"
$ReportsBucket   = "csv-val-reports-$AccountId-$Region"
$ArtifactsBucket = "csv-val-artifacts-$AccountId-$Region"

Write-Host "========================================================================"
Write-Host "CLEANUP CSV QUALITY PIPELINE | $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz') | Region: $Region"
Write-Host "========================================================================"

# 1. Empty pipeline S3 buckets before CloudFormation delete-stack (non-empty buckets block stack deletion)
Clear-S3BucketIfExists -BucketName $InputBucket -AwsRegion $Region
Clear-S3BucketIfExists -BucketName $ReportsBucket -AwsRegion $Region

# 2. Delete CloudFormation stack and wait until complete
aws cloudformation describe-stacks --stack-name $StackName --region $Region 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Deleting CloudFormation stack '$StackName'..."
    aws cloudformation delete-stack --stack-name $StackName --region $Region
    if ($LASTEXITCODE -ne 0) { throw "Failed to initiate stack deletion." }
    Write-Host "Waiting for stack deletion to complete..."
    aws cloudformation wait stack-delete-complete --stack-name $StackName --region $Region
    if ($LASTEXITCODE -ne 0) { throw "Stack deletion did not complete cleanly. Check CloudFormation Events." }
    Write-Host "[OK] CloudFormation stack '$StackName' deleted."
} else {
    Write-Host "[SKIP] Stack '$StackName' does not exist."
}

# 3. Remove bootstrap artifacts bucket outside the stack
Remove-S3BucketIfExists -BucketName $ArtifactsBucket -AwsRegion $Region

# 4. Delete any lingering Lambda log groups recreated during teardown
foreach ($lg in @("/aws/lambda/csv-val-validator", "/aws/lambda/csv-val-loader", "/aws/lambda/csv-val-trigger")) {
    aws logs delete-log-group --log-group-name $lg --region $Region 2>$null
}

# 5. Print official verification summary (Account ID from STS + Timestamp + Remaining = 0)
Write-Host "`n========================================================================"
Write-Host "CLEANUP VERIFIED | Time: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz') | Region: $Region"
Write-Host "========================================================================"
aws sts get-caller-identity --output table

$remStacks     = (aws cloudformation list-stacks --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE ROLLBACK_COMPLETE --region $Region --query "length(StackSummaries[?StackName=='$StackName'])" --output text)
$remSfn        = (aws stepfunctions list-state-machines --region $Region --query "length(stateMachines[?name=='csv-val-pipeline'])" --output text)
$remLambdas    = (aws lambda list-functions --region $Region --query "length(Functions[?starts_with(FunctionName,'csv-val-')])" --output text)
$remLayers     = (aws lambda list-layer-versions --layer-name csv-val-pydantic-py312 --region $Region --query "length(LayerVersions)" --output text)
$remTables     = (aws dynamodb list-tables --region $Region --query "length(TableNames[?starts_with(@,'csv_val')])" --output text)
$remBuckets    = (aws s3api list-buckets --query "length(Buckets[?starts_with(Name,'csv-val-')])" --output text)
$remParams     = (aws ssm describe-parameters --region $Region --query "length(Parameters[?starts_with(Name,'/csv-quality-pipeline/')])" --output text)
$remSns        = (aws sns list-topics --region $Region --query "length(Topics[?ends_with(TopicArn,':csv-val-results-alerts')])" --output text)
$remAlarms     = (aws cloudwatch describe-alarms --alarm-name-prefix csv-val- --region $Region --query "length(MetricAlarms)" --output text)
$remDashboards = (aws cloudwatch list-dashboards --dashboard-name-prefix csv-quality-pipeline --region $Region --query "length(DashboardEntries)" --output text)

Write-Host "Remaining CFN Stacks          : $remStacks"
Write-Host "Remaining Step Functions      : $remSfn"
Write-Host "Remaining csv-val Lambdas     : $remLambdas"
Write-Host "Remaining Pydantic Layers     : $remLayers"
Write-Host "Remaining DynamoDB Tables     : $remTables"
Write-Host "Remaining csv-val S3 Buckets  : $remBuckets"
Write-Host "Remaining SSM Parameters      : $remParams"
Write-Host "Remaining SNS Topics          : $remSns"
Write-Host "Remaining CloudWatch Alarms   : $remAlarms"
Write-Host "Remaining CW Dashboards       : $remDashboards"
