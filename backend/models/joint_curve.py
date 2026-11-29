"""The current production algorithm (joint_model.JointCurve) as a recipe."""
from feature_registry import CORE_FEATURES
from joint_model import HORIZONS, JointCurve


class JointCurveRecipe(JointCurve):
    input_kind = "tabular"
    packages = ("numpy", "scikit-learn", "joblib", "scipy")
    # New artifacts name the district index district_*; the order is the production order.
    default_features = tuple(definition.name for definition in CORE_FEATURES)

    def fit(self, table, y, available, cutoff, sequence=None):
        return super().fit(table, y, available, cutoff)

    def predict(self, table, months=HORIZONS, sequence=None):
        return super().predict(table, months)
