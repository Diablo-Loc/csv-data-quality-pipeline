"""HTML Error Report generator with strict HTML escaping (XSS-safe)."""

from __future__ import annotations

from datetime import datetime, timezone
import html

from .validator import ValidationSummary

def render_html_report(
    summary: ValidationSummary,
    max_html_error_rows: int = 500,
    errors_csv_s3_uri: str | None = None,
) -> str:
    """Render a standalone, escaped HTML5 validation report from a ValidationSummary."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    pass_rate = (
        f"{(summary.valid_count / summary.total_rows) * 100:.1f}%"
        if summary.total_rows > 0
        else "N/A"
    )

    badge_class = {
        "COMPLETED": "badge-ok",
        "COMPLETED_EMPTY": "badge-warn",
        "COMPLETED_WITH_ERRORS": "badge-warn",
        "FAILED_SCHEMA": "badge-err",
    }.get(summary.status, "badge-warn")

    # Breakdown rows by error type
    type_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{v:,}</td></tr>"
        for k, v in sorted(summary.errors_by_type.items())
    ) or "<tr><td colspan='2'>No errors detected</td></tr>"

    # Breakdown rows by column
    col_rows = "".join(
        f"<tr><td><code>{html.escape(k)}</code></td><td>{v:,}</td></tr>"
        for k, v in sorted(summary.errors_by_column.items(), key=lambda item: (-item[1], item[0]))
    ) or "<tr><td colspan='2'>No errors detected</td></tr>"

    # Truncation notice when total errors exceed SSM max-html-error-rows
    truncation_banner = ""
    if summary.error_count > len(summary.sample_errors):
        csv_note = (
            f" Full error export: <code>{html.escape(errors_csv_s3_uri)}</code>."
            if errors_csv_s3_uri
            else " See <code>errors_full.csv</code> for all rows."
        )
        truncation_banner = (
            f"<div class='notice'>Showing first <strong>{len(summary.sample_errors):,}</strong> of "
            f"<strong>{summary.error_count:,}</strong> errors (SSM limit: {max_html_error_rows:,})."
            f"{csv_note}</div>"
        )

    if summary.sample_errors:
        detail_rows = "".join(
            "<tr>"
            f"<td>{item.row_number:,}</td>"
            f"<td><code>{html.escape(item.column)}</code></td>"
            f"<td><span class='tag'>{html.escape(item.error_type)}</span></td>"
            f"<td><code>{html.escape(item.raw_value)}</code></td>"
            f"<td>{html.escape(item.message)}</td>"
            "</tr>"
            for item in summary.sample_errors
        )
    else:
        detail_rows = "<tr><td colspan='5' class='empty'>All rows passed validation.</td></tr>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>CSV Validation Report - {html.escape(summary.job_id)}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 24px; background: #f6f8fa; color: #1f2328; }}
    .container {{ max-width: 1100px; margin: 0 auto; background: #fff; border: 1px solid #d0d7de; border-radius: 8px; padding: 24px; }}
    h1 {{ margin: 0 0 8px; font-size: 22px; }}
    h2 {{ margin: 24px 0 10px; font-size: 16px; border-bottom: 1px solid #d8dee4; padding-bottom: 6px; }}
    .meta {{ color: #57606a; font-size: 13px; margin-bottom: 18px; line-height: 1.6; }}
    .badge {{ display: inline-block; padding: 3px 10px; border-radius: 12px; font-size: 12px; font-weight: 600; }}
    .badge-ok {{ background: #dafbe1; color: #116329; }}
    .badge-warn {{ background: #fff8c5; color: #9a6700; }}
    .badge-err {{ background: #ffebe9; color: #cf222e; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 16px 0; }}
    .card {{ border: 1px solid #d0d7de; border-radius: 6px; padding: 12px; background: #fbfcfd; }}
    .card .label {{ font-size: 12px; color: #57606a; }}
    .card .value {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
    .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ border: 1px solid #d0d7de; padding: 8px 10px; text-align: left; vertical-align: top; word-break: break-word; }}
    th {{ background: #f6f8fa; font-weight: 600; }}
    code {{ background: #eff1f3; padding: 1px 4px; border-radius: 4px; font-size: 12px; }}
    .tag {{ background: #ffebe9; color: #cf222e; padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 600; }}
    .notice {{ background: #fff8c5; border: 1px solid #d4a72c; padding: 10px 12px; border-radius: 6px; margin-bottom: 12px; font-size: 13px; }}
    .empty {{ text-align: center; color: #57606a; padding: 16px; }}
    @media (max-width: 720px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  </style>
</head>
<body>
  <div class="container">
    <h1>CSV Data Quality Validation Report <span class="badge {badge_class}">{html.escape(summary.status)}</span></h1>
    <div class="meta">
      <strong>Job ID:</strong> <code>{html.escape(summary.job_id)}</code> |
      <strong>Source File:</strong> <code>{html.escape(summary.source_name)}</code> |
      <strong>Schema Valid:</strong> {str(summary.schema_valid)} |
      <strong>Generated:</strong> {generated_at}
    </div>

    <div class="cards">
      <div class="card"><div class="label">Total Data Rows</div><div class="value">{summary.total_rows:,}</div></div>
      <div class="card"><div class="label">Valid Rows</div><div class="value">{summary.valid_count:,}</div></div>
      <div class="card"><div class="label">Invalid Rows</div><div class="value">{summary.invalid_count:,}</div></div>
      <div class="card"><div class="label">Duplicate Rows</div><div class="value">{summary.duplicate_count:,}</div></div>
      <div class="card"><div class="label">Total Errors</div><div class="value">{summary.error_count:,}</div></div>
      <div class="card"><div class="label">Pass Rate</div><div class="value">{pass_rate}</div></div>
    </div>

    <div class="grid-2">
      <div>
        <h2>Errors by Type</h2>
        <table>
          <thead><tr><th>Error Type</th><th>Count</th></tr></thead>
          <tbody>{type_rows}</tbody>
        </table>
      </div>
      <div>
        <h2>Errors by Column</h2>
        <table>
          <thead><tr><th>Column</th><th>Count</th></tr></thead>
          <tbody>{col_rows}</tbody>
        </table>
      </div>
    </div>

    <h2>Error Details</h2>
    {truncation_banner}
    <table>
      <thead>
        <tr>
          <th style="width: 70px;">Row</th>
          <th style="width: 140px;">Column</th>
          <th style="width: 150px;">Type</th>
          <th style="width: 200px;">Raw Value</th>
          <th>Message</th>
        </tr>
      </thead>
      <tbody>{detail_rows}</tbody>
    </table>
  </div>
</body>
</html>
"""
