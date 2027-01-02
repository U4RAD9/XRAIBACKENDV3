from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from django.conf import settings
from django.conf.urls.static import static

from users.views import (UserViewSet, DPDPConsentLogViewSet, PartnerProfileViewSet, PartnerServiceRateViewSet,
                            ServiceProviderViewSet,
                            send_otp, verify_otp, signup, authenticate_user, verify_session,
                            forget_mpin, get_visitor_mpin, employee_login,
                            update_password, set_password, tracking_api, send_login_otp, login_with_otp,
                            consultant_exam_api, consultant_exam_submit, consultant_submissions_list,
                            consultant_submission_detail, consultant_submission_download, consultant_submissions_export_csv, submit_technician_onboarding, admin_technician_onboardings,
                            contact_us_submit, admin_contact_inquiries_list, admin_contact_inquiry_detail)
from user_type.views import UserTypeViewSet
from otp_master.views import OtpMasterViewSet
from locations.views import LocationViewSet
from service_group.views import ServiceGroupViewSet
from services.views import ServiceViewSet, get_services_by_group
from price_rate_master.views import PriceRateMasterViewSet, PriceRateMasterLocationViewSet
from offer_master.views import OfferMasterViewSet
from patients.views import PatientViewSet
from slots.views import SlotMasterViewSet, get_slots
from bookings.views import (SlotBookingMasterViewSet, SlotBookingDetailsViewSet,
                              get_price, save_booking, update_booking, get_patient_bookings, get_last_booking,
                              get_all_bookings, get_booking_details, upload_booking_file, create_order, verify_payment,
                              get_booking_payment_status, create_recharge, verify_recharge, pay_booking_with_wallet,
                              get_wallet_balance, razorpay_webhook,
                              get_dashboard_stats, get_technician_bookings, upload_prescription_file, upload_image_file, update_booking_status, update_payment_status,
                              accounts_dashboard_summary, accounts_billable_partners, accounts_billable_cases, accounts_invoices_list, accounts_invoice_detail, accounts_invoice_cases)

router = DefaultRouter()

# Accounts routes
router.register(r'user-types', UserTypeViewSet)
router.register(r'users', UserViewSet)
# Note: otp-master is strictly internal and excluded from REST API routes for security.

# Operations routes
router.register(r'locations', LocationViewSet)
router.register(r'service-groups', ServiceGroupViewSet)
router.register(r'services', ServiceViewSet)
router.register(r'price-rate-master', PriceRateMasterViewSet)
router.register(r'price-rate-master-locations', PriceRateMasterLocationViewSet)
router.register(r'offer-master', OfferMasterViewSet)

router.register(r'slot-master', SlotMasterViewSet)
router.register(r'patients', PatientViewSet)
router.register(r'slot-booking-master', SlotBookingMasterViewSet)
router.register(r'slot-booking-details', SlotBookingDetailsViewSet)
router.register(r'dpdp-consents', DPDPConsentLogViewSet, basename='dpdp-consents')
router.register(r'partner-profiles', PartnerProfileViewSet, basename='partner-profiles')
router.register(r'partner-service-rates', PartnerServiceRateViewSet, basename='partner-service-rates')
router.register(r'service-providers', ServiceProviderViewSet, basename='service-providers')

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(router.urls)),
    path('api/auth/send_otp', send_otp, name='send_otp'),
    path('api/auth/verify_otp', verify_otp, name='verify_otp'),
    path('api/auth/signup', signup, name='signup'),
    path('api/auth/login', authenticate_user, name='login'),
    path('api/auth/verify_session', verify_session, name='verify_session'),
    path('api/auth/send_login_otp', send_login_otp, name='send_login_otp'),
    path('api/auth/login_with_otp', login_with_otp, name='login_with_otp'),
    path('api/auth/employee_login', employee_login, name='employee_login'),
    path('api/auth/forget_mpin', forget_mpin, name='forget_mpin'),
    path('api/auth/update_password', update_password, name='update_password'),
    path('api/auth/set_password', set_password, name='set_password'),
    path('api/auth/get_visitor_mpin', get_visitor_mpin, name='get_visitor_mpin'),
    path('api/tracking/', tracking_api, name='tracking_api'),
    path('api/booking/get_slots', get_slots, name='get_slots'),
    path('api/booking/get_services', get_services_by_group, name='get_services'),
    path('api/booking/get_price', get_price, name='get_price'),
    path('api/booking/save', save_booking, name='save_booking'),
    path('api/booking/update', update_booking, name='update_booking'),
    path('api/booking/patient_bookings', get_patient_bookings, name='patient_bookings'),
    path('api/booking/get_last_booking', get_last_booking, name='get_last_booking'),
    path('api/booking/details/<int:id>', get_booking_details, name='get_booking_details'),
    path('api/booking/upload_file/<int:id>', upload_booking_file, name='upload_booking_file'),
    path('api/booking/upload_prescription/<int:id>', upload_prescription_file, name='upload_prescription_file'),
    path('api/booking/upload_image/<int:id>', upload_image_file, name='upload_image_file'),
    path('api/booking/update_booking_status/<int:id>', update_booking_status, name='update_booking_status'),
    path('api/booking/update_payment_status/<int:id>', update_payment_status, name='update_payment_status'),
    path('api/booking/all_bookings', get_all_bookings, name='all_bookings'),
    path('api/booking/technician_bookings', get_technician_bookings, name='technician_bookings'),
    path('api/booking/dashboard_stats', get_dashboard_stats, name='dashboard_stats'),
    path('api/payment/create_order', create_order, name='create_order'),
    path('api/payment/create_order/', create_order, name='create_order_slash'),
    path('api/payment/verify', verify_payment, name='verify_payment'),
    path('api/payment/verify/', verify_payment, name='verify_payment_slash'),
    path('api/payment/booking/<int:id>', get_booking_payment_status, name='get_booking_payment_status'),
    path('api/payment/booking/<int:id>/', get_booking_payment_status, name='get_booking_payment_status_slash'),
    path('api/payment/webhook', razorpay_webhook, name='razorpay_webhook'),
    path('api/payment/webhook/', razorpay_webhook, name='razorpay_webhook_slash'),
    # App Wallet & Recharge APIs
    path('api/wallet/balance', get_wallet_balance, name='get_wallet_balance'),
    path('api/wallet/balance/', get_wallet_balance, name='get_wallet_balance_slash'),
    path('api/wallet/balance/<int:user_id>', get_wallet_balance, name='get_wallet_balance_user'),
    path('api/wallet/balance/<int:user_id>/', get_wallet_balance, name='get_wallet_balance_user_slash'),
    path('api/wallet/create_recharge', create_recharge, name='create_recharge'),
    path('api/wallet/create_recharge/', create_recharge, name='create_recharge_slash'),
    path('api/wallet/verify_recharge', verify_recharge, name='verify_recharge'),
    path('api/wallet/verify_recharge/', verify_recharge, name='verify_recharge_slash'),
    path('api/wallet/pay_booking', pay_booking_with_wallet, name='pay_booking_with_wallet'),
    path('api/wallet/pay_booking/', pay_booking_with_wallet, name='pay_booking_with_wallet_slash'),
    path('api/consultant/exam/', consultant_exam_api, name='consultant_exam_api'),
    path('api/consultant/exam/submit/', consultant_exam_submit, name='consultant_exam_submit'),
    path('api/consultant/submissions/', consultant_submissions_list, name='consultant_submissions_list'),
    path('api/consultant/submissions/<int:id>/', consultant_submission_detail, name='consultant_submission_detail'),
    path('api/consultant/submissions/<int:id>/download/', consultant_submission_download, name='consultant_submission_download'),
    path('api/consultant/submissions/export-csv/', consultant_submissions_export_csv, name='consultant_submissions_export_csv'),
    path('api/technician-onboarding/submit', submit_technician_onboarding, name='submit_technician_onboarding'),
    path('api/technician-onboarding/submit/', submit_technician_onboarding, name='submit_technician_onboarding_slash'),
    path('api/technician-onboarding/admin', admin_technician_onboardings, name='admin_technician_onboardings'),
    path('api/technician-onboarding/admin/', admin_technician_onboardings, name='admin_technician_onboardings_slash'),
    # Accounts & Billing Dashboard APIs
    path('api/accounts/summary', accounts_dashboard_summary, name='accounts_dashboard_summary'),
    path('api/accounts/summary/', accounts_dashboard_summary, name='accounts_dashboard_summary_slash'),
    path('api/accounts/billable-partners', accounts_billable_partners, name='accounts_billable_partners'),
    path('api/accounts/billable-partners/', accounts_billable_partners, name='accounts_billable_partners_slash'),
    path('api/accounts/billable-cases', accounts_billable_cases, name='accounts_billable_cases'),
    path('api/accounts/billable-cases/', accounts_billable_cases, name='accounts_billable_cases_slash'),
    path('api/accounts/invoices', accounts_invoices_list, name='accounts_invoices_list'),
    path('api/accounts/invoices/', accounts_invoices_list, name='accounts_invoices_list_slash'),
    path('api/accounts/invoices/<int:id>', accounts_invoice_detail, name='accounts_invoice_detail'),
    path('api/accounts/invoices/<int:id>/', accounts_invoice_detail, name='accounts_invoice_detail_slash'),
    path('api/accounts/invoices/<int:id>/cases', accounts_invoice_cases, name='accounts_invoice_cases'),
    path('api/accounts/invoices/<int:id>/cases/', accounts_invoice_cases, name='accounts_invoice_cases_slash'),
    # Contact Us Submissions & Admin Operations Inbox
    path('api/contact-us', contact_us_submit, name='contact_us_submit'),
    path('api/contact-us/', contact_us_submit, name='contact_us_submit_slash'),
    path('api/admin/contact-inquiries', admin_contact_inquiries_list, name='admin_contact_inquiries_list'),
    path('api/admin/contact-inquiries/', admin_contact_inquiries_list, name='admin_contact_inquiries_list_slash'),
    path('api/admin/contact-inquiries/<int:id>', admin_contact_inquiry_detail, name='admin_contact_inquiry_detail'),
    path('api/admin/contact-inquiries/<int:id>/', admin_contact_inquiry_detail, name='admin_contact_inquiry_detail_slash'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
