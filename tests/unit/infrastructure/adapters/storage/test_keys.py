import pytest

from museflow.infrastructure.adapters.storage.keys import to_relative_path


class TestToRelativePath:
    @pytest.mark.parametrize(
        "key",
        [
            pytest.param("", id="empty"),
            pytest.param("/etc/passwd", id="absolute"),
            pytest.param("../other/a.json", id="parent"),
            pytest.param("history/../../other/a.json", id="parent_nested"),
        ],
    )
    def test__invalid(self, key: str) -> None:
        with pytest.raises(ValueError, match="Invalid storage key"):
            to_relative_path(key)

    def test__empty__allowed(self) -> None:
        assert to_relative_path("", allow_empty=True).parts == ()
