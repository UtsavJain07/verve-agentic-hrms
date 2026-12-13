"""The problems onboarding answers with, as problem details."""

from verve.core.errors import Conflict, Forbidden, ValidationFailed


class TemplateInvalid(ValidationFailed):
    """The template breaks a rule, such as revoking access when someone joins (422)."""

    slug = "template-invalid"
    title = "Template invalid"


class NotYourTask(Forbidden):
    """Only the task's assignee, their group, HR and admins act on a task (403)."""

    slug = "not-your-task"
    title = "Not your task"


class TaskState(Conflict):
    """The task is not in a state that allows this action (409)."""

    slug = "task-state"
    title = "Task state"


class TemplateExists(Conflict):
    """A template already covers this kind, department and employment type (409)."""

    slug = "template-exists"
    title = "Template exists"
