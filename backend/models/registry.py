"""Recipe name -> class. A recipe is built as ``RECIPES[name](spec, features)`` and trained with
``fit(table, y, available, cutoff, sequence=None)``; it declares ``input_kind``, ``packages`` (the libraries
whose exact versions its artifact requires) and ``default_features``.
"""
from models.hierarchical_gbm import HierarchicalGBMRecipe
from models.joint_curve import JointCurveRecipe
from models.lstm import LSTMRecipe
from models.spline_curve import SplineCurveRecipe

RECIPES = {
    "joint_curve": JointCurveRecipe,
    "spline_curve": SplineCurveRecipe,
    "hierarchical_gbm": HierarchicalGBMRecipe,
    "lstm": LSTMRecipe,      # Needs torch (requirements-model.txt / requirements-gpu.txt), comparison only.
}
