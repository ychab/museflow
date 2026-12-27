import pytest

from tests.unit.factories.entities.taste import TasteEraFactory
from tests.unit.factories.entities.taste import TasteProfileDataFactory
from tests.unit.factories.entities.taste import TasteProfileFactory


class TestTasteProfileSortTimeline:
    def test__sort_timeline__latest_first(self) -> None:
        eras = [
            TasteEraFactory.build(started_on="2017-01-15"),
            TasteEraFactory.build(started_on="2025-10-02"),
            TasteEraFactory.build(started_on="2020-06-01"),
        ]
        profile = TasteProfileFactory.build(profile=TasteProfileDataFactory.build(taste_timeline=eras))

        timeline = profile.sort_timeline().profile["taste_timeline"]

        assert [era["started_on"] for era in timeline] == ["2025-10-02", "2020-06-01", "2017-01-15"]

    def test__sort_timeline__returns_new_instance(self) -> None:
        eras = [TasteEraFactory.build()]
        profile = TasteProfileFactory.build(profile=TasteProfileDataFactory.build(taste_timeline=eras))
        sorted_profile = profile.sort_timeline()

        assert sorted_profile is not profile
        assert sorted_profile.id == profile.id
        assert sorted_profile.user_id == profile.user_id
        assert sorted_profile.name == profile.name

    def test__sort_timeline__does_not_mutate_original(self) -> None:
        eras = [
            TasteEraFactory.build(started_on="2024-01-01"),
            TasteEraFactory.build(started_on="2025-01-01"),
        ]
        profile = TasteProfileFactory.build(profile=TasteProfileDataFactory.build(taste_timeline=eras))
        original_first = profile.profile["taste_timeline"][0]["started_on"]

        profile.sort_timeline()

        assert profile.profile["taste_timeline"][0]["started_on"] == original_first


class TestTasteProfileName:
    @pytest.mark.parametrize("name", ["main", "rock_2024", "Late-Night", "a" * 64])
    def test__valid(self, name: str) -> None:
        assert TasteProfileFactory.build(name=name).name == name

    @pytest.mark.parametrize("name", ["", "my profile", "rock/indie", "é", "a" * 65])
    def test__invalid(self, name: str) -> None:
        with pytest.raises(ValueError, match="Invalid taste profile name"):
            TasteProfileFactory.build(name=name)

    def test__title__defaults_to_name(self) -> None:
        # A profile exported before the title: it shows its name
        assert TasteProfileFactory.build(name="main", title="").title == "main"
