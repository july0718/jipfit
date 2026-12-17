"""The current production algorithm (joint_model.JointCurve) as a recipe; spec ``engine`` swaps its regressor."""
from feature_registry import CORE_FEATURES
from joint_model import ENGINE_PACKAGES, ENGINES, HORIZONS, JointCurve
from model_contract import check_spec, default_horizon_sources


class JointCurveRecipe(JointCurve):
    input_kind = "tabular"
    packages = ("numpy", "scikit-learn", "joblib", "scipy")
    # New artifacts name the district index district_*; the order is the production order.
    default_features = tuple(definition.name for definition in CORE_FEATURES)

    def __init__(self, spec, features):
        super().__init__(spec, features)
        check_spec("joint_curve", self.spec)
        engine = self.spec.get("engine", "hgb")
        if engine not in ENGINES:
            raise ValueError(f"Unknown engine {engine!r}; choose {', '.join(ENGINES)}")
        if engine in ENGINE_PACKAGES:      # The artifact then requires that library's exact version.
            self.packages = (*type(self).packages, ENGINE_PACKAGES[engine])

    @property
    def horizon_sources(self):
        return default_horizon_sources(HORIZONS)

    def fit(self, table, y, available, cutoff, sequence=None):
        return super().fit(table, y, available, cutoff)

    def predict(self, table, months=HORIZONS, sequence=None):
        return super().predict(table, months)
