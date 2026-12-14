"""RegexEntityExtractor that only uses the symptom lookup table.

The built-in extractor can switch lookup tables on or off, but not pick one, so it
would also use the doctor_name table. Used by configs/F_symptom_lookup_extractor.yml.
"""

from rasa.engine.recipes.default_recipe import DefaultV1Recipe
from rasa.engine.storage.resource import Resource
from rasa.nlu.extractors.regex_entity_extractor import RegexEntityExtractor
from rasa.shared.nlu.training_data.training_data import TrainingData


@DefaultV1Recipe.register(DefaultV1Recipe.ComponentType.ENTITY_EXTRACTOR, is_trainable=True)
class SymptomLookupExtractor(RegexEntityExtractor):
    def train(self, training_data: TrainingData) -> Resource:
        super().train(training_data)
        self.patterns = [p for p in self.patterns if p["name"] == "symptom"]
        self.persist()
        return self._resource
