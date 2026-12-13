"""Tests for AnnotationService: decompose, recompose, validate."""

from __future__ import annotations

import pytest
from pyrung.click import TagMeta

from clicknick.services.annotation_service import AnnotationService


class TestDecomposeComment:
    def test_empty_comment(self) -> None:
        block, meta, text = AnnotationService.decompose_comment("")
        assert block is None
        assert meta is None
        assert text == ""

    def test_plain_text_only(self) -> None:
        block, meta, text = AnnotationService.decompose_comment("Plain comment")
        assert block is None
        assert meta is None
        assert text == "Plain comment"

    def test_annotations_only(self) -> None:
        block, meta, text = AnnotationService.decompose_comment("[readonly, public]")
        assert block is None
        assert meta is not None
        assert meta.readonly is True
        assert meta.public is True
        assert text == ""

    def test_annotations_with_text(self) -> None:
        block, meta, text = AnnotationService.decompose_comment("[min=0, max=100] Temperature")
        assert block is None
        assert meta is not None
        assert meta.min == 0
        assert meta.max == 100
        assert text == "Temperature"

    def test_block_tag_with_annotations(self) -> None:
        block, meta, text = AnnotationService.decompose_comment(
            "<Motor> [readonly] Speed controller"
        )
        assert block is not None
        assert "Motor" in block
        assert meta is not None
        assert meta.readonly is True
        assert text == "Speed controller"

    def test_block_tag_only(self) -> None:
        block, meta, text = AnnotationService.decompose_comment("<Motor>")
        assert block is not None
        assert meta is None
        assert text == ""

    def test_choices_bool(self) -> None:
        _, meta, _ = AnnotationService.decompose_comment("[choices=Bool]")
        assert meta is not None
        assert meta.choices == {0: "False", 1: "True"}

    def test_choices_custom(self) -> None:
        _, meta, _ = AnnotationService.decompose_comment("[choices=Off:0|On:1|Auto:2]")
        assert meta is not None
        assert meta.choices == {0: "Off", 1: "On", 2: "Auto"}

    def test_physical_with_timing(self) -> None:
        _, meta, _ = AnnotationService.decompose_comment(
            "[physical=Sensor, on_delay=50ms, off_delay=10ms]"
        )
        assert meta is not None
        assert meta.physical == "Sensor"
        assert meta.on_delay == "50ms"
        assert meta.off_delay == "10ms"


class TestRecomposeComment:
    def test_round_trip_plain(self) -> None:
        original = "Plain comment"
        block, meta, text = AnnotationService.decompose_comment(original)
        result = AnnotationService.recompose_comment(block, meta, text)
        assert result == original

    def test_round_trip_with_meta(self) -> None:
        original = "[readonly, public] Speed controller"
        block, meta, text = AnnotationService.decompose_comment(original)
        result = AnnotationService.recompose_comment(block, meta, text)
        assert result == original

    def test_preserves_block_tag(self) -> None:
        original = "<Motor> [readonly] Speed"
        block, _, text = AnnotationService.decompose_comment(original)
        new_meta = TagMeta(public=True)
        result = AnnotationService.recompose_comment(block, new_meta, text)
        assert result.startswith("<Motor>")
        assert "[public]" in result
        assert result.endswith("Speed")

    def test_empty_meta_produces_no_brackets(self) -> None:
        result = AnnotationService.recompose_comment(None, TagMeta(), "Hello")
        assert result == "Hello"

    def test_none_meta_produces_no_brackets(self) -> None:
        result = AnnotationService.recompose_comment(None, None, "Hello")
        assert result == "Hello"


class TestValidateMeta:
    def test_valid_empty(self) -> None:
        assert AnnotationService.validate_meta(TagMeta()) == []

    def test_valid_combined(self) -> None:
        meta = TagMeta(public=True, min=0, max=100, uom="psi")
        assert AnnotationService.validate_meta(meta) == []

    def test_readonly_final_conflict(self) -> None:
        meta = TagMeta(readonly=True, final=True)
        errors = AnnotationService.validate_meta(meta)
        assert len(errors) == 1
        assert "readonly" in errors[0] and "final" in errors[0]

    def test_readonly_external_conflict(self) -> None:
        meta = TagMeta(readonly=True, external=True)
        errors = AnnotationService.validate_meta(meta)
        assert len(errors) == 1
        assert "readonly" in errors[0] and "external" in errors[0]

    def test_choices_with_min_conflict(self) -> None:
        meta = TagMeta(choices={0: "Off", 1: "On"}, min=0)
        errors = AnnotationService.validate_meta(meta)
        assert any("choices" in e for e in errors)

    def test_choices_with_max_conflict(self) -> None:
        meta = TagMeta(choices={0: "Off", 1: "On"}, max=100)
        errors = AnnotationService.validate_meta(meta)
        assert any("choices" in e for e in errors)

    def test_min_greater_than_max(self) -> None:
        meta = TagMeta(min=100, max=0)
        errors = AnnotationService.validate_meta(meta)
        assert any("min" in e for e in errors)

    def test_keys_of_two_kinds_conflict(self) -> None:
        meta = TagMeta(physical="Sensor", on_delay="50ms", ramp_on="0.8")
        errors = AnnotationService.validate_meta(meta)
        assert errors == [
            "on_delay (delay) and ramp_on (ramp) are keys of two kinds. A feedback has one kind."
        ]

    def test_each_value_goes_through_pyrungs_parser(self) -> None:
        meta = TagMeta(link="Run", flasher_on="8", flasher_off="8ms")
        errors = AnnotationService.validate_meta(meta)
        assert len(errors) == 1 and errors[0].startswith("flasher_on:")
        meta = TagMeta(link="Run", ramp_on="fast")
        assert AnnotationService.validate_meta(meta) == ["ramp_on: expected a number, got 'fast'"]

    def test_a_kind_missing_a_key(self) -> None:
        errors = AnnotationService.validate_meta(TagMeta(link="Run", flasher_on="8ms"))
        assert errors == ["flasher_on needs flasher_off."]

    def test_a_bare_flag_needs_a_link(self) -> None:
        errors = AnnotationService.validate_meta(TagMeta(toggle=True))
        assert errors == ["toggle in bracket metadata needs link= or physical= beside it."]
        assert AnnotationService.validate_meta(TagMeta(link="Btn", toggle=True)) == []

    def test_system_without_physical_details(self) -> None:
        meta = TagMeta(physical="Sensor", system="Group1")
        errors = AnnotationService.validate_meta(meta)
        assert any("system" in e for e in errors)

    def test_link_without_physical(self) -> None:
        meta = TagMeta(link="EnableField")
        errors = AnnotationService.validate_meta(meta)
        assert any("link" in e for e in errors)

    def test_link_with_a_response_needs_no_physical_name(self) -> None:
        meta = TagMeta(link="Y001", on_delay="2s")
        assert AnnotationService.validate_meta(meta) == []

    def test_link_with_physical_valid(self) -> None:
        meta = TagMeta(link="EnableField", physical="Sensor", on_delay="50ms", off_delay="10ms")
        assert AnnotationService.validate_meta(meta) == []


class TestMetaHasAdvanced:
    def test_empty_meta(self) -> None:
        assert AnnotationService.meta_has_advanced(TagMeta()) is False

    def test_none_meta(self) -> None:
        assert AnnotationService.meta_has_advanced(None) is False

    def test_link_only(self) -> None:
        assert AnnotationService.meta_has_advanced(TagMeta(link="Cmd")) is True

    def test_physical_only(self) -> None:
        assert AnnotationService.meta_has_advanced(TagMeta(physical="Sensor")) is True

    @pytest.mark.parametrize(
        "field",
        ["on_delay", "off_delay", "flasher_on", "timed", "ramp_on", "approach_to", "system"],
    )
    def test_physical_detail_fields(self, field: str) -> None:
        meta = TagMeta(**{field: "value"})  # type: ignore[arg-type]
        assert AnnotationService.meta_has_advanced(meta) is True

    @pytest.mark.parametrize("flag", ["toggle", "maintained"])
    def test_physical_flags(self, flag: str) -> None:
        meta = TagMeta(**{flag: True})  # type: ignore[arg-type]
        assert AnnotationService.meta_has_advanced(meta) is True


class TestUnreadFlags:
    def test_a_flag_that_pyrung_does_not_know_is_not_an_error(self) -> None:
        _block, meta, text = AnnotationService.decompose_comment("[readonly, readonyl] Motor")
        assert meta == TagMeta(readonly=True, unread=("readonyl",))
        assert text == "Motor"
        assert AnnotationService.validate_meta(meta) == []

    def test_the_warning_names_each_flag_but_lock(self) -> None:
        assert AnnotationService.unread_warning(None) == ""
        assert AnnotationService.unread_warning(TagMeta(unread=("lock",))) == ""
        assert AnnotationService.unread_warning(TagMeta(unread=("lock", "spare"))) == (
            "pyrung does not know the flag 'spare'. ClickNick keeps it as it is. "
            "Check its spelling."
        )
        assert AnnotationService.unread_warning(TagMeta(unread=("spare", "WIP"))) == (
            "pyrung does not know the flags 'spare', 'WIP'. ClickNick keeps them as they "
            "are. Check their spelling."
        )
