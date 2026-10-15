"""The real Azure client and the offline mock follow the same AzureBackend contract."""
import inspect

import pytest

from acapilot.azure import AzureClient
from acapilot.backend import AzureBackend
from acapilot.mock import MockAzure

METHODS = sorted(name for name, value in vars(AzureBackend).items()
                 if callable(value) and not name.startswith("_"))


@pytest.mark.parametrize("implementation", [AzureClient, MockAzure])
@pytest.mark.parametrize("name", METHODS)
def test_every_backend_method_exists_with_the_same_parameters(implementation, name):
    assert hasattr(implementation, name), f"{implementation.__name__} is missing {name}()"
    expected = list(inspect.signature(getattr(AzureBackend, name)).parameters)
    actual = list(inspect.signature(getattr(implementation, name)).parameters)
    assert actual == expected, f"{implementation.__name__}.{name}{actual} differs from the contract {expected}"


def test_the_contract_covers_every_public_method_of_the_real_client():
    public = {name for name, _ in inspect.getmembers(AzureClient, inspect.isfunction) if not name.startswith("_")}
    assert public <= set(METHODS), f"add {sorted(public - set(METHODS))} to backend.AzureBackend"


def test_the_mock_is_a_backend():
    mock = MockAzure()
    assert isinstance(mock, AzureBackend)
    assert mock.identity_key() and mock.throttled_recently() is False and mock.calls == 0
    mock.reset_auth()
    mock.probe_https("https://example.invalid")
