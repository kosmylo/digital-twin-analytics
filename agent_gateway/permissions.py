from rest_framework.permissions import BasePermission


class IsOperatorOrDeveloper(BasePermission):
    """
    Your User model has role choices: Operator, Developer.
    Gate agent usage to authenticated users with these roles.
    """
    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        role = getattr(user, "role", None)
        return role in ("Operator", "Developer")


class IsDeveloper(BasePermission):
    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False
        return getattr(user, "role", None) == "Developer"