"""Recipe name -> class. A recipe is built as ``RECIPES[name](spec, features)`` and trained with
``fit(table, y, available, cutoff, sequence=None)``; it declares ``input_kind``, ``packages`` (the libraries
whose exact versions its artifact requires) and ``default_features``.
"""
from models.joint_curve import JointCurveRecipe

RECIPES = {"joint_curve": JointCurveRecipe}
