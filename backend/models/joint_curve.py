"""The current production algorithm (joint_model.JointCurve) as a recipe."""
from joint_model import HORIZONS, JointCurve
from model_contract import CURRENT_JOINT_CURVE_FEATURES


class JointCurveRecipe(JointCurve):
    input_kind = "tabular"
    packages = ("numpy", "scikit-learn", "joblib", "scipy")
    default_features = CURRENT_JOINT_CURVE_FEATURES

    def fit(self, table, y, available, cutoff, sequence=None):
        return super().fit(table, y, available, cutoff)

    def predict(self, table, months=HORIZONS, sequence=None):
        return super().predict(table, months)
