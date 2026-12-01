from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class ComplaintPagination(StandardPagination):
    """The complaint list shows 20 at a time, with Previous / Next."""
    page_size = 20
