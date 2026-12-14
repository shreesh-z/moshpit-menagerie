"""Randomizers: functions that return :class:`~moshpit_menagerie.core.recipe.Recipe` objects.

They never render.  Save the recipe, edit it if you like, then ``moshpit-menagerie recipe run``.
These are not registered modes; the CLI exposes them as ``moshpit-menagerie random ...``.
"""

from moshpit_menagerie.modes.random.chaos_dice import chaos_dice
from moshpit_menagerie.modes.random.logistic_chaos import logistic_chaos
from moshpit_menagerie.modes.random.markov_schedule import markov_schedule
from moshpit_menagerie.modes.random.mutate import mutants, mutate
from moshpit_menagerie.modes.random.predator_prey import predator_prey

__all__ = [
    "chaos_dice",
    "logistic_chaos",
    "markov_schedule",
    "mutants",
    "mutate",
    "predator_prey",
]
