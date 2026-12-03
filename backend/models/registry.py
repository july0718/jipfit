"""Recipe name -> class. A recipe is built as ``RECIPES[name](spec, features)`` and trained with
``fit(table, y, available, cutoff, sequence=None)``; it declares ``input_kind``, ``packages`` (the libraries
whose exact versions its artifact requires) and ``default_features``.
"""
from models.joint_curve import JointCurveRecipe
from models.lstm import LSTMRecipe
from models.mid_direct import MidDirectRecipe

RECIPES = {
    "joint_curve": JointCurveRecipe,
    "lstm": LSTMRecipe,      # Needs torch (requirements-model.txt / requirements-gpu.txt), comparison only.
    "mid_direct": MidDirectRecipe,     # W7: 3/6/12 joint curve + direct 24 months (plan-w7-mid24 §B2).
}
