from pymongo.errors import OperationFailure

from app.core.errors import (
    MONGO_AUTH_MESSAGE,
    MONGO_PERMISSION_MESSAGE,
    describe_exception,
    mongo_operation_message,
)


def test_bad_credentials_get_a_clear_message():
    atlas = OperationFailure("bad auth : Authentication failed.", code=8000)
    standard = OperationFailure("Authentication failed.", code=18)
    assert mongo_operation_message(atlas) == MONGO_AUTH_MESSAGE
    assert mongo_operation_message(standard) == MONGO_AUTH_MESSAGE
    assert "username or password" in describe_exception(atlas)


def test_missing_permissions_get_a_clear_message():
    exc = OperationFailure("not authorized on aria_chatbot to execute command", code=13)
    assert mongo_operation_message(exc) == MONGO_PERMISSION_MESSAGE


def test_other_database_errors_are_not_relabelled():
    assert mongo_operation_message(OperationFailure("something else", code=2)) is None
