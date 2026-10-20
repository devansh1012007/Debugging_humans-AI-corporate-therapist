
from rest_framework import permissions
from .models import OrgNode


class IsHierarchicalSuperior(permissions.BasePermission):
    """Object level permission for the organisation chart.

    A requester may act on their own node and on any node below it, at any
    depth.  The tree is walked level by level, so a manager keeps access to
    the whole subtree below them.
    """

    def has_object_permission(self, request, view, obj):
        requester_node = getattr(request.user, "org_node", None)
        if requester_node is None:
            return False
        if requester_node.id == obj.id:
            return True
        return self._is_descendant(requester_node.id, obj.id)

    @staticmethod
    def descendant_ids(ancestor_id):
        """The ids of every node below ``ancestor_id``.

        The tree is walked level by level, so a manager keeps access to the
        whole subtree below them.  A cycle in the tree must not turn the walk
        into an endless loop.
        """
        descendants = set()
        visited = {ancestor_id}
        frontier = [ancestor_id]
        while frontier:
            children = list(
                OrgNode.objects.filter(parent_id__in=frontier).values_list("id", flat=True)
            )
            if not children:
                break
            children = [child for child in children if child not in visited]
            if not children:
                break
            visited.update(children)
            descendants.update(children)
            frontier = children
        return descendants

    @classmethod
    def _is_descendant(cls, ancestor_id, target_id):
        """Whether ``target_id`` sits somewhere below ``ancestor_id``."""
        return target_id in cls.descendant_ids(ancestor_id)
