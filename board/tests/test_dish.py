"""The main dish, out of menus that are written as those of a real kitchen. The dishes are made up, no kitchen has them."""

from __future__ import annotations

import pytest

from boardkeeper.sources.dish import dish


@pytest.mark.parametrize("choice, told", [
    ("Comets", ["COMETS"]), ("Comet Puffs, Moon Rings, Cloud Dip", ["COMET PUFFS"]),
    ("Fluffy Cloud & Stardust, Comet Ring, Moonbeams", ["FLUFFY CLOUD", "& STARDUST"]),
    ("Comet  Puffs or Rocket Puffs, Dips, Rings", ["COMET PUFFS", "OR ROCKET PUFFS"]),
    ("Bumpy Moon Rocket  or Flat Shooting Stars, Dust", ["BUMPY MOON", "ROCKET"]),
    ("Comet Slab Foldover or Rocket Slab Foldover on WG Cloud, Dots", ["COMET SLAB", "FOLDOVER"]),
    ("Moonpuff or Rocket Puff  with ice or fire, Rings", ["MOONPUFF", "OR ROCKET PUFF"]),
    ("WG Ribbons with Starballs or Comets, WG Ring", ["RIBBONS WITH", "STARBALLS OR COMETS"]),
    ("WG Ribbons with Moon Grown Starballs in Dust, Dots", ["RIBBONS WITH", "MOON GROWN STARBALLS"]),
    ("WG Ribbons with Moon Grown Starball Dust Galactica, Dots", ["RIBBONS"]),
    ("Moss or Fern or Stardust on a Very Long Cloud", ["MOSS OR FERN", "OR STARDUST"]),
    ("Extra Long  Hot Dog in a WW Cloud, Dust, Rings", ["EXTRA LONG", "HOT DOG IN A CLOUD"]),
    ("Comet and Interstellar Clusters,  Cloud Dust", ["COMET AND", "INTERSTELLAR CLUSTERS"]),
    ("Upside-Down Crater Pie:  Baked Moon, Dust", ["UPSIDE-DOWN", "CRATER PIE"]),
    ("MOON SLAB BAR: Smooth or Bumpy Slab on WG Cloud, Dots", ["MOON SLAB BAR"]),
    ("Ribbon Bar:  WG Loops or Rings, Dust (Red) or Diced Moon", ["RIBBON BAR"]),
    ("COMET BAR: c/o Moonpuff or Rocket Puff, Ice or Fire", ["COMET BAR"]),
    ("Star Twigs (warm), Dip", ["STAR TWIGS"]),
    ("Slowly Baked Moon Pie With Extra Crunchy Stars And Stripes Forever", ["SLOWLY BAKED", "MOON PIE"]),
    ("Extra Crunchy Oven Baked Moon Star Comet Casserole Surprise", ["EXTRA CRUNCHY", "OVEN BAKED MOON STAR"]),
])  # fmt: skip
def test_the_main_dish_comes_first_and_ends_in_no_small_word(choice: str, told: list[str]) -> None:
    assert dish([choice, "Leaf Box, Ring"], 14, 21) == told
    assert not told or (len(told[0]) <= 14 and all(len(line) <= 21 for line in told))


@pytest.mark.parametrize("choices, building, told", [
    (["A/B/C Comet, Dip", "D/E/F  Star's, Dip"], ["E"], ["STAR'S"]), (["A/B/C: Comet, Dip", "D/E/F: Ribbon Bar: Loops"], ["B"], ["COMET"]),
    (["Acorn:  Comet, Dots", "Birch:  Ribbons, Extra Dust"], ["birch"], ["RIBBONS"]), (["Acorn Hill:  Comet", "Birch Hill:  Ribbons"], ["B", "Birch  Hill"], ["RIBBONS"]),
    (["JUNE SURPRISE:  ACORN: Comets, Dip, OAK AND BIRCH: Baked Moon, Dip, ELM: Rings"], ["Birch"], ["BAKED MOON"]), (["Moon Puffs, Dust"], ["B"], ["MOON PUFFS"]),
    (["COMET BAR: c/o Moonpuff, r/f Ice"], ["C", "F"], ["COMET BAR"]), (["Moon Puffs", "R/F Ice"], ["F"], ["MOON PUFFS"]),
    (["A/B Comet, Dip", "D/E Rings, Dip"], ["C", "Acorn"], []), (["Acorn:  Comet, Dots", "Birch:  Ribbons"], ["Elm", "A"], []), (["Acorn:  Birch Hill:  Ribbons"], ["Acorn"], []),
    (["M&M Moon: Vanilla"], ["M"], ["M&M MOON"]), (["M & N Moon: Vanilla", "Elm: Rings"], ["M"], []), (["M/N: Puffs", "O: Rings"], ["O"], ["RINGS"]), (["Oak & Birch: Puffs"], ["Birch"], ["PUFFS"]),
    (["June Surprise: ACORN: Comet Day 9, BIRCH: Rings"], ["Acorn"], []), (["Birchwood: Comet", "Elm: Rings"], ["Birch"], [])])
def test_of_a_menu_for_several_buildings_ours_has_its_own_dish(choices: list[str], building: list[str], told: list[str]) -> None:
    assert dish(choices, 14, 21, building) == told


@pytest.mark.parametrize("choices", [
    [], [""], ["A/B/C Comet, Dip", "D/E/F Comet, Dip"], ["A/B/C  Star's"], ["A/B Ribbons over Dust, C/D Clusters"],
    ["Acorn:  Comet, Dots", "Birch:  Ribbons"], ["Acorn: Comet"], ["Acorn Hill:  Comet", "Birch Hill:  Ribbons"], ["Acorn Middle School: Comet"],
    ["MAY MANAGERS' CHOICE:  ACORN: Comets, BIRCH: Rings"], ["June Mgr. Choice:   Moon Puffs, Dust"], ["Mgr. Choice June 9, 2026:  ACORN:  Puffs"],
    ["Manager's Choice Comet Day   (many comets), Leaves"], ["Star Monday: ACORN: Comet"],
    ["Dust or Comet and Dust Meteor Cluster Deluxe, Leaves"], ["Moss or Fern or Dust and Comet Extra Long Meteor Foldover"], ["x" * 25], ["with"], ["Supercalifragilistic or Moon"],
])  # fmt: skip
def test_rather_no_dish_than_a_wrong_one(choices: list[str]) -> None:
    assert dish(choices, 14, 21) == []
