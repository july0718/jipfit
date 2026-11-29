"""Operational extra features. None yet.

A module ``<name>.py`` here defines
  FEATURES: list of feature_registry.FeatureDef (kind="extra")
  compute(db, keys, anchor) -> DataFrame with complex_id, area_group and one column per feature
The panel export and refresh.publish call the same function, so training and serving see the same values.
"""
import importlib
import pkgutil


def load_providers():
    names = sorted(module.name for module in pkgutil.iter_modules(__path__) if not module.name.startswith("_"))
    return [importlib.import_module(f"{__name__}.{name}") for name in names]
