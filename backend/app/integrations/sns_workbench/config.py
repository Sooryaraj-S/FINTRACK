from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SNSSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    sns_base_url: str | None = None
    sns_api_key: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_auth_header_name: str = "Authorization"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_auth_scheme: str = "Bearer"
    sns_callback_secret: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_secret_header: str = "X-SNS-Callback-Secret"
    sns_timeout_seconds: float = Field(default=10.0, gt=0, le=300)
    sns_max_retries: int = Field(default=2, ge=0, le=10)
    sns_enabled: bool = False

    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_transaction_url: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_payment_reminder_url: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_daily_summary_url: str | None = None
    sns_wf_weekly_summary_url: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_monthly_report_url: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_expense_alert_url: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_wf_financial_alert_url: str | None = None

    # UNVERIFIED: confirm against SNS Workbench docs
    sns_response_root_field: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_response_execution_reference_field: str = "execution_reference"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_body_path: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_event_id_outbound_field: str | None = None
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_event_id_field: str = "event_id"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_status_field: str = "status"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_execution_reference_field: str = "execution_reference"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_result_summary_field: str = "result_summary"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_error_field: str = "error"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_completed_value: str = "completed"
    # UNVERIFIED: confirm against SNS Workbench docs
    sns_callback_failed_value: str = "failed"

    sns_expense_threshold_amount: float = Field(default=100_000.0, ge=0)
    sns_expense_stddev_multiplier: float = Field(default=3.0, ge=0)
    sns_outstanding_threshold_amount: float = Field(default=100_000.0, ge=0)

    def workflow_urls(self) -> dict[str, str | None]:
        return {
            "transaction": self.sns_wf_transaction_url,
            "payment_reminder": self.sns_wf_payment_reminder_url,
            "daily_summary": self.sns_wf_daily_summary_url,
            "weekly_summary": self.sns_wf_weekly_summary_url,
            "monthly_report": self.sns_wf_monthly_report_url,
            "expense_alert": self.sns_wf_expense_alert_url,
            "financial_alert": self.sns_wf_financial_alert_url,
        }


def redact_sensitive_text(value: str | None, settings: SNSSettings) -> str | None:
    if value is None:
        return None
    for secret in sorted(
        (secret for secret in (settings.sns_api_key, settings.sns_callback_secret) if secret),
        key=len,
        reverse=True,
    ):
        value = value.replace(secret, "[REDACTED]")
    return value


def get_settings() -> SNSSettings:
    return SNSSettings()
