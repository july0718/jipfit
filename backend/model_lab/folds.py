"""The evaluation folds (plan-model-lab §13-1, plan-long-horizon §3-3): the one table training,
comparison, baselines and promotion read.

Each fold trains once at its cutoff and then only the inputs move through its six test months. Training uses a
target of anchor m and horizon h only when m+h+2 <= cutoff; evaluation only when m+h+2 <= asof. Time decay,
bias correction and interval calibration follow the same two rules.

Selection folds choose a candidate. F2021..F2024 are the short-horizon core selection folds; F2018..F2020
extend selection across full 5-year cycles for 7-horizon models. F2025 is the regression guard.
"""
from dataclasses import dataclass

SELECTION, REGRESSION = "selection", "regression"


@dataclass(frozen=True)
class Fold:
    name: str
    cutoff: str     # Artifacts of the fold are trained at this month.
    first: str      # First and last test anchor month.
    last: str
    asof: str       # Targets count as known by this month (short-horizon default; long uses panel.asof).
    role: str
    group: str = "core"  # "long" | "core" | "regression"


LONG_SELECTION_FOLDS = (
    Fold("F2018", "2018-04", "2018-04", "2018-09", "2026-11", SELECTION, "long"),    # 상승 초입 → 고점 → 하락
    Fold("F2019", "2019-04", "2019-04", "2019-09", "2026-11", SELECTION, "long"),    # 저금리 상승 → 하락 → 회복
    Fold("F2020", "2020-04", "2020-04", "2020-09", "2026-11", SELECTION, "long"),    # 급등 → 급락 → 반등
)
SHORT_FOLDS = (
    Fold("F2021", "2021-04", "2021-04", "2021-09", "2022-11", SELECTION, "core"),    # 상승 막바지
    Fold("F2022", "2022-04", "2022-04", "2022-09", "2023-11", SELECTION, "core"),    # 하락
    Fold("F2023", "2023-04", "2023-04", "2023-09", "2024-11", SELECTION, "core"),    # 회복
    Fold("F2024", "2024-04", "2024-04", "2024-09", "2025-11", SELECTION, "core"),    # 상승
    Fold("F2025", "2025-04", "2025-04", "2025-09", "2026-11", REGRESSION, "regression"),   # 강한 상승
)
FOLDS = SHORT_FOLDS
ALL_FOLDS = LONG_SELECTION_FOLDS + SHORT_FOLDS
BY_NAME = {fold.name: fold for fold in ALL_FOLDS}


def folds_for_horizons(horizons):
    """Return the full evaluation fold set for a model's horizons (5 folds for short, 8 for 7-horizon)."""
    return ALL_FOLDS if any(int(h) > 12 for h in horizons) else SHORT_FOLDS


def select_folds(text):
    """``selection``, ``short_selection``, ``long_selection``, ``regression``, ``all``, ``all_long``,
    or fold names separated by commas, in table order."""
    if text == "all":
        return list(FOLDS)
    if text in ("all_long", "long_all"):
        return list(ALL_FOLDS)
    if text in (SELECTION, "short_selection"):
        return [fold for fold in SHORT_FOLDS if fold.role == SELECTION]
    if text == "long_selection":
        return [fold for fold in ALL_FOLDS if fold.role == SELECTION]
    if text == REGRESSION:
        return [fold for fold in ALL_FOLDS if fold.role == REGRESSION]
    names = [name.strip() for name in str(text).split(",")]
    unknown = [name for name in names if name not in BY_NAME]
    if unknown:
        raise ValueError(f"Unknown fold {', '.join(unknown)}; choose selection, short_selection, "
                         f"long_selection, regression, all, all_long or {', '.join(BY_NAME)}")
    return [fold for fold in ALL_FOLDS if fold.name in names]


def artifact_name(recipe, fold):
    return f"{recipe}-{fold.cutoff}.joblib"


def fold_path(directory, fold):
    """The one artifact ``<recipe>-<cutoff>.joblib`` of a fold in a directory."""
    found = sorted(directory.glob(f"*-{fold.cutoff}.joblib"))
    if len(found) != 1:
        raise ValueError(f"{directory} needs exactly one *-{fold.cutoff}.joblib for {fold.name}, "
                         f"found {len(found)}")
    return found[0]
