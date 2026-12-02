from rest_framework import viewsets
from webportal_core.permissions import DenyAllAccess
from .models import OtpMaster
from .serializers import OtpMasterSerializer

class OtpMasterViewSet(viewsets.ModelViewSet):
    queryset = OtpMaster.objects.none()
    serializer_class = OtpMasterSerializer
    permission_classes = [DenyAllAccess]
