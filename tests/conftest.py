import json
import pytest
from row151.pack import SAMPLE, parse


@pytest.fixture
def raw():
    return SAMPLE.read_bytes()


@pytest.fixture
def data(raw):
    return json.loads(raw)


@pytest.fixture
def pack(raw):
    return parse(raw, public=True)


@pytest.fixture
def anyio_backend():
    return "asyncio"
