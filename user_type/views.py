from rest_framework import viewsets
from webportal_core.permissions import IsAdminOrReadOnly
from .models import UserType
from .serializers import UserTypeSerializer

class UserTypeViewSet(viewsets.ModelViewSet):
    queryset = UserType.objects.all()
    serializer_class = UserTypeSerializer
    permission_classes = [IsAdminOrReadOnly]
