from django.utils import timezone
from .models import FollowUp


def complete_for_visit(visit):
    """A finished visit closes this person's pending follow-ups for that client."""
    FollowUp.objects.filter(client=visit.client, assigned_to=visit.user, status=FollowUp.Status.PENDING).update(
        status=FollowUp.Status.DONE, completed_at=timezone.now(), completed_by_visit=visit)


def create_from_visit(visit):
    """If the visit set a next follow-up date, schedule it for the same person."""
    if visit.next_followup_date:
        FollowUp.objects.create(client=visit.client, visit=visit, assigned_to=visit.user, assigned_by=visit.user,
                                due_date=visit.next_followup_date, note=visit.next_action)
