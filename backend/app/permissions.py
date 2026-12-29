"""Who may do what. Anything not listed here is refused."""

from enum import StrEnum


class Role(StrEnum):
    FOUNDER = "founder"
    TEAM_LEAD = "team_lead"
    MEMBER = "member"
    FINANCE = "finance"


class Permission(StrEnum):
    MANAGE_MEMBERS = "manage_members"
    VIEW_AUDIT = "view_audit"
    VIEW_TEAM = "view_team"
    CREATE_TASKS = "create_tasks"
    MANAGE_CONNECTIONS = "manage_connections"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.FOUNDER: frozenset(
        {
            Permission.MANAGE_MEMBERS,
            Permission.VIEW_AUDIT,
            Permission.VIEW_TEAM,
            Permission.CREATE_TASKS,
            Permission.MANAGE_CONNECTIONS,
        }
    ),
    Role.TEAM_LEAD: frozenset({Permission.VIEW_TEAM, Permission.CREATE_TASKS}),
    Role.MEMBER: frozenset({Permission.VIEW_TEAM}),
    Role.FINANCE: frozenset(),
}


def permissions_for(role: str) -> frozenset[Permission]:
    return ROLE_PERMISSIONS.get(role, frozenset())
