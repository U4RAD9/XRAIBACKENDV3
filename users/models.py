import uuid
import datetime
from django.db import models
from django.utils import timezone
from user_type.models import UserType

class User(models.Model):
    id = models.AutoField(primary_key=True)
    user_type = models.ForeignKey(UserType, on_delete=models.CASCADE, db_column='user_type_id')
    user_name = models.CharField(max_length=100, unique=True)
    password = models.CharField(max_length=255)
    mobile_number = models.CharField(max_length=20, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    added_date = models.DateTimeField(auto_now_add=True)
    updated_date = models.DateTimeField(auto_now=True, null=True, blank=True)
    full_name = models.CharField(max_length=200, null=True, blank=True)
    mpin = models.CharField(max_length=50, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    gender = models.CharField(max_length=10, null=True, blank=True)
    age = models.IntegerField(null=True, blank=True)
    first_name = models.CharField(max_length=100, null=True, blank=True)
    last_name = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return self.user_name


class UserLocationHistory(models.Model):
    legacy_location_id = models.IntegerField(
        db_column="LocationID"
    )

    user = models.ForeignKey(
        "users.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column="UserID",
        related_name="location_history",
    )

    longitude = models.FloatField()
    latitude = models.FloatField()

    timestamp = models.DateTimeField(
        db_column="TimeStamp"
    )

    slot_booking = models.ForeignKey(
        "bookings.SlotBookingMaster",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column="SlotBookingID",
        related_name="location_history",
    )

    class Meta:
        db_table = "users_location_history"
        indexes = [
            models.Index(fields=["user", "timestamp"]),
            models.Index(fields=["slot_booking"]),
            models.Index(fields=["timestamp"]),
        ]

    def __str__(self):
        return f"{self.user_id} - {self.timestamp}"


class LegacyPermission(models.Model):
    permission_id = models.IntegerField(
        primary_key=True,
        db_column="ID"
    )

    user = models.ForeignKey(
        "users.User",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        db_column="User ID",
        related_name="legacy_permissions",
    )

    controller = models.CharField(
        max_length=50,
        null=True,
        blank=True,
    )

    action = models.CharField(
        max_length=50,
        null=True,
        blank=True,
    )

    class Meta:
        db_table = "legacy_permissions"

    def __str__(self):
        return f"{self.controller} - {self.action}"

class VisitType(models.Model):
    visit_type_id = models.IntegerField(
        primary_key=True,
        db_column="VISITTYPEID"
    )

    visit_type_name = models.CharField(
        max_length=100,
        db_column="VISITTYPENAME"
    )

    is_active = models.BooleanField(
        default=True,
        db_column="ISACTIVE"
    )

    trial353 = models.CharField(
        max_length=10,
        null=True,
        blank=True,
        db_column="TRIAL353"
    )

    class Meta:
        db_table = "visit_type"

    def __str__(self):
        return self.visit_type_name


def generate_consent_id():
    date_str = timezone.now().strftime('%Y%m%d')
    prefix = f"XRAI-DPDP-{date_str}-"
    existing_today = DPDPConsentLog.objects.filter(consent_id__startswith=prefix).values_list('consent_id', flat=True)
    max_seq = 0
    for cid in existing_today:
        try:
            suffix = cid.split('-')[-1]
            num = int(suffix)
            if num > max_seq:
                max_seq = num
        except (ValueError, IndexError):
            pass

    new_seq = max_seq + 1
    while DPDPConsentLog.objects.filter(consent_id=f"{prefix}{new_seq}").exists():
        new_seq += 1

    return f"{prefix}{new_seq}"


class DPDPConsentLog(models.Model):
    STATUS_CHOICES = (
        ('ACTIVE', 'Active'),
        ('PENDING_WITHDRAWAL', 'Pending Withdrawal'),
        ('WITHDRAWN', 'Withdrawn'),
        ('EXPIRED', 'Expired'),
    )

    consent_id = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        help_text="Unique verifiable consent reference (e.g. XRAI-DPDP-YYYYMMDD-1)"
    )
    user = models.ForeignKey(
        'users.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column='user_id',
        related_name='dpdp_consent_logs',
        help_text="Associated user account"
    )
    patient_number = models.CharField(
        max_length=30,
        db_index=True,
        help_text="Patient mobile number or unique contact identifier"
    )
    patient_id = models.IntegerField(
        null=True,
        blank=True,
        help_text="Assigned User ID / Patient ID"
    )
    full_name = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text="Full name of the data principal"
    )
    email = models.EmailField(
        null=True,
        blank=True,
        help_text="Email of the data principal"
    )
    shared_otp = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        help_text="The OTP verified by the user to authenticate and record consent"
    )
    notice_version = models.CharField(
        max_length=50,
        default='DPDP-1.0',
        help_text="Version of DPDP Notice and Consent Request"
    )
    notice_title = models.CharField(
        max_length=255,
        default='Digital Personal Data Protection Act, 2023 Consent Notice'
    )
    consent_timestamp = models.DateTimeField(
        default=timezone.now,
        help_text="Timestamp when the user accepted consent on the notice"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        help_text="Server audit timestamp when record was persisted"
    )
    updated_at = models.DateTimeField(
        auto_now=True
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='ACTIVE',
        db_index=True
    )
    consented_purposes = models.JSONField(
        default=dict,
        blank=True,
        help_text="Granular consent selections with full clause sentences"
    )
    consent_statement = models.TextField(
        default="I hereby consent to collection and processing of my data for availing Diagnostic Services and relevant services in the manner described in the notice here."
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Extra contextual audit metadata (channel, device, referrer, withdrawal history)"
    )

    class Meta:
        db_table = 'dpdp_consent_logs'
        verbose_name = 'DPDP Consent Log'
        verbose_name_plural = 'DPDP Consent Logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['consent_id']),
            models.Index(fields=['patient_number']),
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.consent_id} | {self.patient_number} | {self.status}"


class ConsultantExamResponse(models.Model):
    STATUS_CHOICES = (
        ('DRAFT', 'In Progress / Draft'),
        ('SUBMITTED', 'Submitted'),
        ('EVALUATED', 'Evaluated'),
        ('APPROVED', 'Approved'),
    )

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        'users.User',
        on_delete=models.CASCADE,
        related_name='consultant_exam_responses',
        help_text="The consultant user who answered this exam packet"
    )
    exam_title = models.CharField(
        max_length=255,
        default="Clinical Case Examination Packet"
    )
    answers = models.JSONField(
        default=dict,
        blank=True,
        help_text="Full dictionary of all answers keyed by question/case identifiers"
    )
    current_view = models.CharField(
        max_length=50,
        default='intro',
        help_text="Last active view/tab of the consultant (e.g. intro, 1..13, closing)"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='DRAFT'
    )
    progress_stats = models.JSONField(
        default=dict,
        blank=True,
        help_text="Computed completion statistics (e.g. answered units, total units)"
    )
    compiled_summary = models.TextField(
        blank=True,
        null=True,
        help_text="Compiled human-readable text of all answers"
    )
    admin_notes = models.TextField(
        blank=True,
        null=True,
        help_text="Administrative notes or evaluation feedback on this consultant submission"
    )
    evaluated_at = models.DateTimeField(null=True, blank=True)
    evaluated_by = models.ForeignKey(
        'users.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='evaluated_consultant_exams',
        help_text="Admin user who evaluated or approved this submission"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    last_saved_at = models.DateTimeField(auto_now=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'consultant_exam_responses'
        ordering = ['-last_saved_at']
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['last_saved_at']),
        ]

    def __str__(self):
        return f"Consultant {self.user.user_name} - {self.exam_title} ({self.status})"



class TechnicianOnboarding(models.Model):
    STATUS_CHOICES = [
        ('PENDING', 'Pending Review'),
        ('APPROVED', 'Approved / Working'),
        ('REJECTED', 'Rejected'),
    ]

    full_name = models.CharField(max_length=255)
    mobile_number = models.CharField(max_length=20, db_index=True)
    email = models.EmailField(blank=True, null=True)
    gender = models.CharField(max_length=20)
    dob = models.DateField(null=True, blank=True)
    address = models.TextField()
    city = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    pincode = models.CharField(max_length=20, blank=True, null=True)
    work_location = models.CharField(max_length=255, help_text="Current location of work")
    skills = models.JSONField(default=list, blank=True, help_text="Skills / Area of work list")
    education_qualification = models.CharField(max_length=255)
    years_of_experience = models.CharField(max_length=50)
    experience_details = models.TextField(blank=True, null=True)
    photo = models.FileField(upload_to='technician_onboarding/photos/', blank=True, null=True)
    live_photo = models.FileField(upload_to='technician_onboarding/live_photos/', blank=True, null=True)
    account_holder_name = models.CharField(max_length=255, blank=True, null=True)
    bank_name = models.CharField(max_length=255, blank=True, null=True)
    account_number = models.CharField(max_length=100, blank=True, null=True)
    ifsc_code = models.CharField(max_length=50, blank=True, null=True)
    branch_name = models.CharField(max_length=255, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    agreed_rates = models.TextField(blank=True, null=True, help_text="Agreed rates / payout terms for technician")
    admin_notes = models.TextField(blank=True, null=True)
    email_sent = models.BooleanField(default=False)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        'users.User',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_technician_onboardings'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'technician_onboardings'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['mobile_number']),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.mobile_number}) - {self.status}"


class EncryptedCharField(models.TextField):
    """
    Transparently encrypts sensitive strings at rest in the database (PAN, GSTIN)
    using authenticated encryption (`users.crypto`) while presenting cleanly in ORM/Admin.
    """
    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        from .crypto import decrypt_value
        return decrypt_value(value)

    def to_python(self, value):
        if value is None or not isinstance(value, str):
            return value
        if value.startswith('encv1:'):
            from .crypto import decrypt_value
            return decrypt_value(value)
        return value

    def get_prep_value(self, value):
        val = super().get_prep_value(value)
        if val is None or val == '':
            return val
        from .crypto import encrypt_value
        return encrypt_value(val)

    def formfield(self, **kwargs):
        from django import forms
        defaults = {'widget': forms.TextInput(attrs={'class': 'vTextField'})}
        defaults.update(kwargs)
        return super().formfield(**defaults)


class PartnerProfile(models.Model):
    """
    Billing, Tax, and Invoice Buyer details for Partner clients.
    Linked 1-to-1 with a Partner login account (`User` with user_type='Partner').
    Sensitive tax numbers (PAN, GSTIN) are encrypted at rest in the database.
    """
    id = models.AutoField(primary_key=True)
    user = models.OneToOneField(
        'users.User',
        on_delete=models.CASCADE,
        related_name='partner_profile',
        limit_choices_to={'user_type__user_type_name__iexact': 'Partner'},
        help_text="Select the Partner login account for this billing client"
    )
    company_name = models.CharField(
        max_length=255,
        help_text="Buyer / Client Legal Name shown on Invoice (e.g. Guardian Angel Homecare)"
    )
    billing_address = models.TextField(
        blank=True,
        default='',
        help_text="Full billing street address"
    )
    city = models.CharField(max_length=100, blank=True, null=True)
    state_name = models.CharField(
        max_length=100,
        blank=True,
        default='',
        help_text="State Name (e.g. Kerala, Haryana, Karnataka)"
    )
    state_code = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text="GST State Code / Pincode shown as State Code on Invoice"
    )
    pincode = models.CharField(max_length=20, blank=True, null=True)
    pan_number = EncryptedCharField(
        blank=True,
        null=True,
        help_text="10-character PAN (Stored encrypted in DB)"
    )
    gst_number = EncryptedCharField(
        blank=True,
        null=True,
        help_text="15-character GSTIN (Stored encrypted in DB; leave blank if unregistered)"
    )
    is_gst_applicable = models.BooleanField(
        default=False,
        help_text="Keep unchecked for GST-exempt diagnostic reporting (Tax Amount: NIL)"
    )
    contact_person = models.CharField(max_length=200, blank=True, null=True)
    contact_phone = models.CharField(max_length=20, blank=True, null=True)
    billing_email = models.EmailField(blank=True, null=True)
    payment_terms = models.CharField(
        max_length=100,
        default='15 Days',
        help_text="Mode/Terms of Payment shown on Invoice (e.g. 15 Days, 30 Days)"
    )
    invoice_prefix = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Optional custom invoice series prefix (defaults to U4RAD/X/...)"
    )
    notes = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'partner_profiles'
        verbose_name = 'Partner / Client Billing Profile'
        verbose_name_plural = 'Partner / Client Billing Profiles'
        ordering = ['company_name']

    def __str__(self):
        return f"{self.company_name} (@{self.user.user_name})"


class PartnerServiceRate(models.Model):
    """
    Optional contracted per-case rate overrides for a Partner (used when billing Option C is selected;
    otherwise Accounts invoicing defaults to each completed booking's net_amount).
    """
    id = models.AutoField(primary_key=True)
    partner_profile = models.ForeignKey(
        PartnerProfile,
        on_delete=models.CASCADE,
        related_name='service_rates'
    )
    service_group = models.ForeignKey(
        'service_group.ServiceGroup',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )
    service = models.ForeignKey(
        'services.Service',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )
    fixed_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Agreed fixed rate per completed case for this partner (INR)"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'partner_service_rates'
        verbose_name = 'Partner Service Rate'
        verbose_name_plural = 'Partner Service Rates'
        ordering = ['partner_profile', 'service_group']

    def __str__(self):
        label = (
            self.service.service_name if self.service
            else (self.service_group.service_group_name if self.service_group else 'All Services')
        )
        return f"{self.partner_profile.company_name} - {label}: ₹{self.fixed_rate}"


from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender=User)
def ensure_partner_profile_for_partner_user(sender, instance, **kwargs):
    """
    Automatically creates a linked PartnerProfile whenever a User is created
    (or updated) with UserType = 'Partner', so every client immediately
    appears in Partner / Client Billing Profiles without manual setup.
    """
    role_name = (instance.user_type.user_type_name if instance.user_type else '').strip().lower()
    if role_name == 'partner':
        PartnerProfile.objects.get_or_create(
            user=instance,
            defaults={
                'company_name': instance.full_name or instance.user_name,
                'billing_address': '',
                'state_name': '',
                'contact_phone': instance.mobile_number or '',
                'billing_email': instance.email or None,
                'payment_terms': '15 Days',
                'is_active': instance.is_active,
            }
        )


class ContactInquiry(models.Model):
    """Stores public Contact Us form submissions for the Operations Admin inbox."""
    STATUS_CHOICES = [
        ('NEW', 'New'),
        ('IN_PROGRESS', 'In Progress'),
        ('RESOLVED', 'Resolved'),
    ]

    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)
    phone = models.CharField(max_length=20, blank=True, default='')
    message = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='NEW', db_index=True)
    admin_notes = models.TextField(blank=True, default='')
    handled_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='handled_contact_inquiries'
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'contact_inquiries'
        verbose_name = 'Contact Us Inquiry'
        verbose_name_plural = 'Contact Us Inquiries'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.email}) - {self.status}"


class ServiceProvider(models.Model):
    """Dedicated Service Provider profile card linked 1-to-1 with a Technician User."""
    id = models.AutoField(primary_key=True)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='service_provider_profile',
    )
    name = models.CharField(max_length=255)
    designation = models.CharField(max_length=150, blank=True, default='')
    age = models.CharField(max_length=50, blank=True, default='')
    gender = models.CharField(max_length=20, blank=True, default='Male')
    experience = models.CharField(max_length=100, blank=True, default='')
    contact = models.CharField(max_length=30, blank=True, default='')
    image = models.FileField(upload_to='service_providers/', null=True, blank=True)
    about = models.TextField(blank=True, default='')
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'service_providers'
        verbose_name = 'Service Provider'
        verbose_name_plural = 'Service Providers'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.name} ({self.designation or 'Technician'})"
