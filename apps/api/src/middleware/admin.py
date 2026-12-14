from fastapi import HTTPException, status, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from ..models import User, Role
from ..models.database import get_db
from .access import Principal, Requirement, can_access, guard
from .auth import get_current_user


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


@guard(Requirement("admin"))
async def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Middleware to check if current user is admin (ADMIN_EMAILS)"""
    if not can_access(Principal.from_user(current_user), Requirement("admin")):
        raise _forbidden("Admin access required")
    return current_user


@guard(Requirement("admin_flag"))
async def require_admin_flag(current_user: User = Depends(get_current_user)) -> User:
    """Admin by the `user.is_admin` column (former inline checks of roles.py and ecowatt refresh).

    Deliberately distinct from `require_admin` (ADMIN_EMAILS): merging both would change who has access.
    """
    if not can_access(Principal.from_user(current_user), Requirement("admin_flag")):
        raise _forbidden("Admin access required")
    return current_user


async def _principal_with_role(current_user: User, db: AsyncSession) -> tuple[User | None, Principal]:
    """Load the user's role permissions and build the principal the guards decide on."""
    result = await db.execute(
        select(User)
        .where(User.id == current_user.id)
        .options(selectinload(User.role).selectinload(Role.permissions))
    )
    user = result.scalar_one_or_none()
    permissions = user.role.permissions if user and user.role else None
    return user, Principal.from_user(current_user, permissions)


def require_permission(resource: str):  # type: ignore[no-untyped-def]
    """Dependency factory to check if user has permission for a resource"""
    requirement = Requirement("permission", resource=resource)

    @guard(requirement)
    async def permission_checker(
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db, scope="function")
    ) -> User:
        # Admin has all permissions (no DB round trip, as before)
        if can_access(Principal.from_user(current_user), requirement):
            return current_user

        user, principal = await _principal_with_role(current_user, db)
        if user is None or not can_access(principal, requirement):
            raise _forbidden(f"Access denied: {resource} permission required")
        return user

    return permission_checker


def require_action(resource: str, action: str):  # type: ignore[no-untyped-def]
    """Dependency factory to check if user has a specific action permission for a resource"""
    requirement = Requirement("action", resource=resource, action=action)

    @guard(requirement)
    async def action_checker(
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db, scope="function")
    ) -> User:
        # Admin has all permissions (no DB round trip, as before)
        if can_access(Principal.from_user(current_user), requirement):
            return current_user

        user, principal = await _principal_with_role(current_user, db)
        if user is None or not can_access(principal, requirement):
            raise _forbidden(f"Access denied: {resource}.{action} permission required")
        return user

    return action_checker
