import json
import re
from django import forms
from django.contrib import admin
from .crypto import mask_sensitive
from .models import (
    User,
    LegacyPermission,
    VisitType,
    UserLocationHistory,
    DPDPConsentLog,
    ConsultantExamResponse,
    TechnicianOnboarding,
    PartnerProfile,
    PartnerServiceRate,
    ServiceProvider,
)


class PrettyJSONWidget(forms.Textarea):
    def format_value(self, value):
        if value is None or value == "":
            return ""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except Exception:
                return value
        return json.dumps(value, indent=2, ensure_ascii=False)


class DPDPConsentLogForm(forms.ModelForm):
    class Meta:
        model = DPDPConsentLog
        fields = '__all__'
        widgets = {
            'consented_purposes': PrettyJSONWidget(attrs={
                'rows': 18,
                'style': 'font-family: Consolas, Monaco, monospace; font-size: 13px; line-height: 1.5; width: 100%; white-space: pre-wrap; padding: 10px; border-radius: 6px;'
            }),
            'metadata': PrettyJSONWidget(attrs={
                'rows': 6,
                'style': 'font-family: Consolas, Monaco, monospace; font-size: 13px; line-height: 1.5; width: 100%; white-space: pre-wrap; padding: 10px; border-radius: 6px;'
            }),
        }


@admin.register(ServiceProvider)
class ServiceProviderAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'user', 'designation', 'contact', 'experience', 'active', 'created_at')
    list_filter = ('active', 'gender')
    search_fields = ('name', 'designation', 'contact', 'user__full_name', 'user__mobile_number')
    ordering = ('-created_at',)


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user_name",
        "full_name",
        "email",
        "mobile_number",
        "user_type",
        "is_active",
        "added_date",
        "updated_date",
    )

    list_filter = (
        "user_type",
        "is_active",
        "gender",
    )

    search_fields = (
        "user_name",
        "full_name",
        "email",
        "mobile_number",
    )

    ordering = ("-id",)


@admin.register(UserLocationHistory)
class UserLocationHistoryAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "legacy_location_id",
        "longitude",
        "latitude",
        "timestamp",
        "slot_booking",
    )

    list_filter = (
        "timestamp",
    )

    search_fields = (
        "user__user_name",
        "user__full_name",
        "legacy_location_id",
    )

    ordering = ("-timestamp",)


@admin.register(LegacyPermission)
class LegacyPermissionAdmin(admin.ModelAdmin):
    list_display = (
        "permission_id",
        "user",
        "controller",
        "action",
    )

    list_filter = (
        "controller",
        "action",
    )

    search_fields = (
        "controller",
        "action",
        "user__user_name",
        "user__full_name",
    )

    ordering = ("permission_id",)


@admin.register(VisitType)
class VisitTypeAdmin(admin.ModelAdmin):
    list_display = (
        "visit_type_id",
        "visit_type_name",
        "is_active",
        "trial353",
    )

    list_filter = (
        "is_active",
    )

    search_fields = (
        "visit_type_name",
    )

    ordering = ("visit_type_id",)


@admin.register(DPDPConsentLog)
class DPDPConsentLogAdmin(admin.ModelAdmin):
    form = DPDPConsentLogForm
    list_display = (
        "consent_id",
        "patient_id",
        "patient_number",
        "full_name",
        "shared_otp",
        "status",
        "notice_version",
        "consent_timestamp",
        "created_at",
    )
    list_filter = (
        "status",
        "notice_version",
        "created_at",
    )
    search_fields = (
        "consent_id",
        "patient_number",
        "patient_id",
        "full_name",
        "email",
        "shared_otp",
    )
    readonly_fields = (
        "consent_id",
        "created_at",
        "updated_at",
    )
    ordering = ("-created_at",)


class ConsultantExamResponseForm(forms.ModelForm):
    class Meta:
        model = ConsultantExamResponse
        fields = '__all__'
        widgets = {
            'answers': PrettyJSONWidget(attrs={
                'rows': 16,
                'style': 'font-family: Consolas, Monaco, monospace; font-size: 13px; line-height: 1.5; width: 100%; white-space: pre-wrap; padding: 10px; border-radius: 6px;'
            }),
            'progress_stats': PrettyJSONWidget(attrs={
                'rows': 5,
                'style': 'font-family: Consolas, Monaco, monospace; font-size: 13px; line-height: 1.5; width: 100%; white-space: pre-wrap; padding: 10px; border-radius: 6px;'
            }),
            'compiled_summary': forms.Textarea(attrs={
                'rows': 12,
                'style': 'font-family: Consolas, Monaco, monospace; font-size: 12px; line-height: 1.4; width: 100%; white-space: pre-wrap; padding: 10px; border-radius: 6px;'
            }),
            'admin_notes': forms.Textarea(attrs={
                'rows': 4,
                'style': 'font-family: sans-serif; font-size: 13px; line-height: 1.5; width: 100%; padding: 10px; border-radius: 6px;'
            }),
        }


@admin.register(ConsultantExamResponse)
class ConsultantExamResponseAdmin(admin.ModelAdmin):
    form = ConsultantExamResponseForm
    list_display = (
        "id",
        "user",
        "exam_title",
        "status",
        "current_view",
        "last_saved_at",
        "submitted_at",
        "evaluated_at",
        "evaluated_by",
        "started_at",
    )
    list_filter = (
        "status",
        "last_saved_at",
        "submitted_at",
        "evaluated_at",
    )
    search_fields = (
        "user__user_name",
        "user__full_name",
        "user__mobile_number",
        "exam_title",
        "admin_notes",
    )
    readonly_fields = (
        "started_at",
        "last_saved_at",
    )
    ordering = ("-last_saved_at",)


@admin.register(TechnicianOnboarding)
class TechnicianOnboardingAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "full_name",
        "mobile_number",
        "work_location",
        "education_qualification",
        "years_of_experience",
        "agreed_rates",
        "email_sent",
        "status",
        "created_at",
    )
    list_filter = (
        "status",
        "years_of_experience",
        "created_at",
    )
    search_fields = (
        "full_name",
        "mobile_number",
        "email",
        "city",
        "address",
        "work_location",
        "education_qualification",
    )
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-created_at",)


class PartnerProfileAdminForm(forms.ModelForm):
    class Meta:
        model = PartnerProfile
        fields = '__all__'

    def clean_pan_number(self):
        pan = (self.cleaned_data.get('pan_number') or '').strip().upper()
        if pan and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', pan):
            raise forms.ValidationError("Invalid PAN format. Expected 10 characters like AADCU5592R.")
        return pan or None

    def clean_gst_number(self):
        gst = (self.cleaned_data.get('gst_number') or '').strip().upper()
        if gst and not re.match(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$', gst):
            raise forms.ValidationError("Invalid GSTIN format. Expected 15 characters like 06AADCU5592R1ZH.")
        return gst or None


class PartnerServiceRateInline(admin.TabularInline):
    model = PartnerServiceRate
    extra = 1
    fields = ("service_group", "service", "fixed_rate", "is_active")


@admin.register(PartnerProfile)
class PartnerProfileAdmin(admin.ModelAdmin):
    form = PartnerProfileAdminForm
    inlines = [PartnerServiceRateInline]
    list_display = (
        "id",
        "company_name",
        "get_partner_username",
        "state_name",
        "pincode",
        "get_masked_pan",
        "get_masked_gst",
        "payment_terms",
        "is_active",
        "updated_at",
    )
    list_filter = ("is_active", "is_gst_applicable", "state_name", "payment_terms")
    search_fields = (
        "company_name",
        "user__user_name",
        "user__full_name",
        "user__mobile_number",
        "city",
        "state_name",
        "pincode",
        "contact_person",
    )
    readonly_fields = ("created_at", "updated_at")
    ordering = ("company_name",)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "user":
            kwargs["queryset"] = User.objects.filter(user_type__user_type_name__iexact='Partner').order_by('user_name')
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description="Partner Login", ordering="user__user_name")
    def get_partner_username(self, obj):
        return obj.user.user_name if obj.user else "-"

    @admin.display(description="PAN (Encrypted)")
    def get_masked_pan(self, obj):
        return mask_sensitive(obj.pan_number, 3, 2) if obj.pan_number else "-"

    @admin.display(description="GSTIN (Encrypted)")
    def get_masked_gst(self, obj):
        return mask_sensitive(obj.gst_number, 4, 3) if obj.gst_number else "-"


@admin.register(PartnerServiceRate)
class PartnerServiceRateAdmin(admin.ModelAdmin):
    list_display = ("id", "partner_profile", "service_group", "service", "fixed_rate", "is_active", "updated_at")
    list_filter = ("is_active", "service_group", "partner_profile")
    search_fields = ("partner_profile__company_name", "service__service_name", "service_group__service_group_name")


