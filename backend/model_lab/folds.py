"""The evaluation folds (plan-model-lab §13-1): the one table training, comparison, baselines and promotion
read.

Each fold trains once at its cutoff and then only the inputs move through its six test months. Training uses a
target of anchor m and horizon h only when m+h+2 <= cutoff; evaluation only when m+h+2 <= asof. Time decay,
bias correction and interval calibration follow the same two rules.

Selection folds choose a candidate. The 2025-04 months had been looked at before the targets were set, so
F2025 only checks that nothing got worse.
"""
from dataclasses import dataclass

SELECTION, REGRESSION = "selection", "regression"


@dataclass(frozen=True)
class Fold:
    name: str
    cutoff: str     # Artifacts of the fold are trained at this month.
    first: str      # First and last test anchor month.
    last: str
    asof: str       # Targets count as known by this month.
    role: str


FOLDS = (
    Fold("F2021", "2021-04", "2021-04", "2021-09", "2022-11", SELECTION),    # 상승 막바지
    Fold("F2022", "2022-04", "2022-04", "2022-09", "2023-11", SELECTION),    # 하락
    Fold("F2023", "2023-04", "2023-04", "2023-09", "2024-11", SELECTION),    # 회복
    Fold("F2024", "2024-04", "2024-04", "2024-09", "2025-11", SELECTION),    # 상승
    Fold("F2025", "2025-04", "2025-04", "2025-09", "2026-11", REGRESSION),   # 강한 상승
)
BY_NAME = {fold.name: fold for fold in FOLDS}


def select_folds(text):
    """``selection``, ``regression``, ``all`` or fold names separated by commas, in table order."""
    if text == "all":
        return list(FOLDS)
    if text in (SELECTION, REGRESSION):
        return [fold for fold in FOLDS if fold.role == text]
    names = [name.strip() for name in str(text).split(",")]
    unknown = [name for name in names if name not in BY_NAME]
    if unknown:
        raise ValueError(f"Unknown fold {', '.join(unknown)}; choose selection, regression, all or "
                         f"{', '.join(BY_NAME)}")
    return [fold for fold in FOLDS if fold.name in names]


def artifact_name(recipe, fold):
    return f"{recipe}-{fold.cutoff}.joblib"


def fold_path(directory, fold):
    """The one artifact ``<recipe>-<cutoff>.joblib`` of a fold in a directory."""
    found = sorted(directory.glob(f"*-{fold.cutoff}.joblib"))
    if len(found) != 1:
        raise ValueError(f"{directory} needs exactly one *-{fold.cutoff}.joblib for {fold.name}, "
                         f"found {len(found)}")
    return found[0]
