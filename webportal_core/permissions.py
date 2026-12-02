from rest_framework.permissions import BasePermission, SAFE_METHODS

ADMIN_ROLE_NAMES = {'admin', 'superadmin'}


class IsAdminOrReadOnly(BasePermission):
    """
    Requires an authenticated token (via middleware `request.user_info`).
    Allows SAFE_METHODS (GET/HEAD/OPTIONS) to authenticated users, and restricts
    mutations (POST/PUT/PATCH/DELETE) strictly to Admin/SuperAdmin roles.
    """
    def has_permission(self, request, view):
        user_info = getattr(request, 'user_info', None)
        if not user_info or not user_info.get('UserID'):
            return False
        if request.method in SAFE_METHODS:
            return True
        u_type = str(user_info.get('UserType', '')).strip().lower()
        return u_type in ADMIN_ROLE_NAMES


class DenyAllAccess(BasePermission):
    """Permanently blocks external access to internal tables such as OtpMaster."""
    def has_permission(self, request, view):
        return False
