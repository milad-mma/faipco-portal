"""
تمام مدل‌ها اینجا import می‌شوند تا:
1. Alembic برای autogenerate migrations آن‌ها را در metadata ببیند
2. رفرنس‌های رشته‌ای بین مدل‌ها (مثل Mapped["Site"]) در زمان اجرا درست resolve شوند
"""
from app.models.user import User, Role, Permission, RolePermission, UserRole, UserPermission  # noqa: F401
from app.models.site import (  # noqa: F401
    AttendanceMapping,
    AttendanceMappingMode,
    DbType,
    Site,
    SiteConnection,
    SyncStatus,
)
from app.models.employee import Department, Employee, EmployeeMapping  # noqa: F401
from app.models.birthday_reaction import BirthdayReaction, BirthdayReactionEmoji  # noqa: F401
from app.models.notice import (  # noqa: F401
    Notice,
    NoticeAttachment,
    NoticeTarget,
    NoticePriority,
    NoticeStatus,
    NoticeTargetType,
    NoticeType,
)
from app.models.sync_log import SyncLog, SyncRunStatus  # noqa: F401
from app.models.push_subscription import PushSubscription  # noqa: F401
from app.models.push_dispatch import PushDispatchJob, PushDispatchDelivery  # noqa: F401
from app.models.notice_read import NoticeRead  # noqa: F401
from app.models.notice_archive import NoticeArchive  # noqa: F401
from app.models.vehicle import Vehicle  # noqa: F401
from app.models.system_setting import SystemSetting  # noqa: F401
from app.models.payroll_receipt import PayrollReceipt  # noqa: F401
from app.models.attendance_card_receipt import AttendanceCardReceipt  # noqa: F401
from app.models.ip_allowlist_entry import IpAllowlistEntry  # noqa: F401
from app.models.gps_activity_log import GpsActivityLog  # noqa: F401
from app.models.presence_session import PresenceSession  # noqa: F401
from app.models.birthday_message_template import BirthdayMessageTemplate  # noqa: F401
from app.models.rate_limit import LoginAttempt, MessageRateLimit  # noqa: F401
from app.models.login_security import CaptchaChallenge, LoginSecurityEvent  # noqa: F401
from app.models.mobile_device import (  # noqa: F401
    DevicePairingCode,
    GeofenceEvent,
    MobileAppExemption,
    MobileAppRelease,
    MobileDevice,
)
from app.models.usage_stat import UsageStat  # noqa: F401
from app.models.server_stat import ServerStat  # noqa: F401
from app.models.feedback import FeedbackMessage, FeedbackReply, ProhibitedPhrase  # noqa: F401
from app.models.backup_settings import BackupRetentionMode, BackupScheduleType, BackupSettings  # noqa: F401
from app.models.smtp_settings import SmtpEncryptionMode, SmtpSettings  # noqa: F401
from app.models.sms_settings import SmsSendingType, SmsSettings  # noqa: F401
from app.models.password_reset_token import PasswordResetChannel, PasswordResetToken  # noqa: F401
from app.models.verification_code import VerificationCode  # noqa: F401
from app.models.evaluation import (  # noqa: F401
    EvaluationDepartmentSupervisor,
    EvaluationExemption,
    EvaluationManager,
    EvaluationManagerAssignment,
    EvaluationShiftAssignment,
    EvaluationShiftLead,
)
from app.models.leave_request import (  # noqa: F401
    LeaveRequestApprover,
    LeaveRequestHrOfficer,
    LeaveRequestMapping,
    LeaveRequestReassignment,
    LeaveRequestType,
)
from app.models.evaluation_content import (  # noqa: F401
    EvaluationCategory,
    EvaluationForm,
    EvaluationFormStatus,
    EvaluationPeriod,
    EvaluationPeriodStatus,
    EvaluationQuestion,
    EvaluationQuestionOption,
    EvaluationQuestionType,
)
from app.models.evaluation_process import (  # noqa: F401
    Evaluation,
    EvaluationAnswer,
    EvaluationAssignment,
    EvaluationAssignmentStatus,
    EvaluationStatus,
)
from app.models.insurance import (  # noqa: F401
    InsuranceDocument,
    InsuranceMember,
    InsuranceRegistration,
    InsuranceRegistrationGrant,
    InsuranceSiteSetting,
)
from app.models.family import FamilyChangeLog, FamilyDocument, FamilyMember, FamilyProfile, FamilySiteSetting  # noqa: F401
from app.models.bank_account import (  # noqa: F401
    BankDefinition,
    EmployeeBankAccount,
    EmployeeBankAccountHistory,
    EmployeeBankTerms,
)
from app.models.site_transfer import SiteTransfer  # noqa: F401
from app.models.termination_reason import TerminationReasonAlias, TerminationReasonCategory  # noqa: F401
from app.models.error_log import ErrorLog, ErrorLogOccurrence  # noqa: F401
from app.models.loan import (  # noqa: F401
    LoanInstallment,
    LoanPolicy,
    LoanRequest,
    LoanRequestEvent,
    LoanRequestGuarantor,
    LoanServiceOverride,
    LoanSiteSettings,
    LoanType,
)
from app.models.advance import (  # noqa: F401
    AdvanceGroupMember,
    AdvanceRequest,
    AdvanceRequestEvent,
    AdvanceSettings,
    AdvanceTier,
)
from app.models.user_session import UserSession  # noqa: F401
from app.models.office_automation import (  # noqa: F401
    OaAttachment, OaAttachmentSettings, OaAuditEvent, OaFile, OaLetter, OaLetterAccess, OaLetterVersion, OaNote,
    OaLetterRelation, OaNotificationLog, OaNotificationOutbox, OaNotificationPref, OaRecipient, OaSecretary, OaTask, OaTaskAttachment, OaTemplate,
    OaTemplateVersion, OaSecretariat, OaNumberCounter, OaIssuedNumber, OaSignatureVersion, OaApprovalStep, OaTaskTransfer,
)
from app.models.profile_photo import ProfilePhotoRequest  # noqa: F401
from app.models.careers import CareerApplication, CareerPageSetting  # noqa: F401

from app.models.certificate import Policy as CertificatePolicy, Certificate  # noqa: F401
