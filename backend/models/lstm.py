"""LSTM over the 18-month sequences plus the table features (W8, plan-model-improvement §6-1). Comparison only.

The sequence (months × channels, NaN where unknown) goes through an LSTM; its last state is joined with the
table features and an MLP outputs the 3/6/12-month log changes at once. Same targets, label mask and sample
weights as joint_curve: horizon weights 1/1/``year_weight``, time decay ``half_life`` on the label's
availability, each origin month the same total weight. There is no curve constraint between the horizons.

Early stopping holds out the last ``valid_months`` origin months before the cutoff (inside the training data)
and keeps the weights of the best epoch. The inner split is honest: the standardization uses the training rows only,
and a training row keeps only the targets already known at the first validation month (the validation rows are
weighted as at the cutoff, as the final model is judged). A horizon with no mature validation target stops the fit
(``validation_rows_by_horizon_`` records the counts). torch is imported only here: the service image has no torch, so these
artifacts are read where torch is installed (requirements-model.txt or requirements-gpu.txt).

Spec: hidden 64, layers 1, dropout 0.1, epochs 60, patience 8, batch 1024, learning_rate 1e-3,
weight_decay 1e-5, huber 0.1, valid_months 16, seed 42, device "auto" (cuda when available), year_weight 2,
half_life 48.
"""
import copy

import numpy as np
import pandas as pd

from feature_registry import CORE_FEATURES
from joint_model import HORIZONS

DEFAULTS = {"hidden": 64, "layers": 1, "dropout": 0.1, "epochs": 60, "patience": 8, "batch": 1024,
            "learning_rate": 1e-3, "weight_decay": 1e-5, "huber": 0.1, "valid_months": 16, "seed": 42,
            "device": "auto", "year_weight": 2.0, "half_life": 48}


def _standardize(values, mean, scale):
    """(x - mean) / scale with NaN -> 0, plus a 1/0 column per input saying the value was missing."""
    missing = ~np.isfinite(values)
    scaled = np.where(missing, 0.0, (np.nan_to_num(values) - mean) / scale)
    return np.concatenate([scaled, missing.astype(np.float32)], axis=-1).astype(np.float32)


def _moments(values, axis):
    mean = np.nanmean(values, axis=axis)
    scale = np.nanstd(values, axis=axis)
    mean = np.where(np.isfinite(mean), mean, 0.0)
    scale = np.where(np.isfinite(scale) & (scale > 1e-9), scale, 1.0)
    return mean.astype(np.float32), scale.astype(np.float32)


def sample_weights(table, y, available, cutoff, spec):
    """(n, 3) weights of the known labels, 0 where the label is unknown (joint_curve's weighting)."""
    known = np.isfinite(y)
    weight = known * np.array([1.0, 1.0, float(spec["year_weight"])])
    half = float(spec["half_life"])
    if half:
        age = np.maximum(0, pd.Period(cutoff, freq="M").ordinal - available)
        weight = weight * np.exp2(-age / half)
    density = table.groupby("month").month.transform("size").to_numpy()
    return weight / density[:, None]


class LSTMRecipe:
    input_kind = "sequence"
    packages = ("numpy", "pandas", "torch")
    default_features = tuple(definition.name for definition in CORE_FEATURES)
    horizons = tuple(int(h) for h in HORIZONS)

    def __init__(self, spec, features):
        unknown = [key for key in spec if key not in DEFAULTS and key not in ("id", "features")]
        if unknown:
            raise ValueError(f"Unknown lstm spec keys: {', '.join(unknown)}")
        self.spec = {**DEFAULTS, **dict(spec)}
        self.features = list(features)

    # -- inputs ------------------------------------------------------------------------------------------
    def _inputs(self, table, sequence):
        steps = _standardize(sequence.values.astype(np.float32), self.seq_mean_, self.seq_scale_)
        steps = np.concatenate([steps, sequence.mask[..., None].astype(np.float32)], axis=-1)
        flat = _standardize(table[self.features].to_numpy(np.float32), self.tab_mean_, self.tab_scale_)
        return steps, flat

    def _network(self, steps_width, flat_width):
        import torch
        from torch import nn

        spec = self.spec

        class Net(nn.Module):
            def __init__(self):
                super().__init__()
                self.lstm = nn.LSTM(steps_width, spec["hidden"], num_layers=spec["layers"], batch_first=True,
                                    dropout=spec["dropout"] if spec["layers"] > 1 else 0.0)
                self.head = nn.Sequential(nn.Linear(spec["hidden"] + flat_width, spec["hidden"]), nn.ReLU(),
                                          nn.Dropout(spec["dropout"]), nn.Linear(spec["hidden"], len(HORIZONS)))

            def forward(self, steps, flat):
                _, (state, _) = self.lstm(steps)
                return self.head(torch.cat([state[-1], flat], dim=1))

        return Net()

    def _device(self):
        import torch

        wanted = self.spec["device"]
        if wanted == "auto":
            return "cuda" if torch.cuda.is_available() else "cpu"
        return wanted

    # -- training ----------------------------------------------------------------------------------------
    def fit(self, table, y, available, cutoff, sequence=None):
        import torch

        if sequence is None:
            raise ValueError("The lstm recipe needs sequence inputs")
        spec = self.spec
        torch.manual_seed(int(spec["seed"]))
        rng = np.random.default_rng(int(spec["seed"]))
        cutoff = pd.Period(cutoff, freq="M")
        y = np.asarray(y, dtype=np.float32)
        months = pd.PeriodIndex(table.month, freq="M").asi8
        first_valid = (cutoff - int(spec["valid_months"])).ordinal
        valid = months >= first_valid
        if valid.all() or not valid.any():
            raise ValueError("Early stopping needs training rows before and inside the validation months")
        # Standardization from the training rows only: the validation rows do not shape the inputs they are judged on.
        self.seq_mean_, self.seq_scale_ = _moments(
            sequence.values[~valid].reshape(-1, sequence.values.shape[-1]), 0)
        self.tab_mean_, self.tab_scale_ = _moments(table[self.features].to_numpy(np.float64)[~valid], 0)
        steps, flat = self._inputs(table, sequence)
        weight = sample_weights(table, y, available, cutoff, spec).astype(np.float32)
        # A training target counts only if it was known at the first validation month; validation targets stay as
        # known at the cutoff.
        weight[(~valid)[:, None] & (np.asarray(available) > first_valid)] = 0.0
        self.validation_rows_by_horizon_ = {str(h): int((weight[valid, j] > 0).sum())
                                            for j, h in enumerate(self.horizons)}
        for horizon, count in self.validation_rows_by_horizon_.items():
            if not count:
                raise ValueError(f"Early stopping has no mature validation target for the {horizon}m horizon; "
                                 "raise valid_months")
        if not (weight[~valid] > 0).any():
            raise ValueError("No training target is known before the validation months")
        weight = weight / weight[weight > 0].mean()
        target = np.nan_to_num(y)
        self.cutoff_, self.training_rows_ = str(cutoff), int(len(table))
        self.validation_rows_ = int(valid.sum())

        device = self._device()
        net = self._network(steps.shape[-1], flat.shape[-1]).to(device)
        optimizer = torch.optim.AdamW(net.parameters(), lr=spec["learning_rate"], weight_decay=spec["weight_decay"])
        loss_function = torch.nn.HuberLoss(reduction="none", delta=spec["huber"])

        def tensors(rows):
            return [torch.as_tensor(part[rows], device=device) for part in (steps, flat, target, weight)]

        def loss_of(batch):
            s, f, t, w = batch
            return (loss_function(net(s, f), t) * w).sum() / w.sum().clamp_min(1e-12)

        train_rows = np.flatnonzero(~valid)
        held_out = tensors(np.flatnonzero(valid))
        best, best_loss, waited, self.history_ = None, np.inf, 0, []
        for _ in range(int(spec["epochs"])):
            net.train()
            order, size = rng.permutation(train_rows), int(spec["batch"])
            for start in range(0, len(order), size):
                optimizer.zero_grad()
                loss = loss_of(tensors(order[start:start + size]))
                loss.backward()
                optimizer.step()
            net.eval()
            with torch.no_grad():
                current = float(loss_of(held_out))
            self.history_.append(current)
            if current < best_loss - 1e-6:
                best, best_loss, waited = copy.deepcopy(net.state_dict()), current, 0
            else:
                waited += 1
                if waited >= int(spec["patience"]):
                    break
        self.best_epoch_ = int(np.argmin(self.history_)) + 1
        # Kept as plain arrays (the network class is built inside a method and cannot be pickled).
        self.widths_ = (int(steps.shape[-1]), int(flat.shape[-1]))
        self.weights_ = {key: value.detach().cpu().numpy() for key, value in best.items()}
        return self

    def __getstate__(self):
        state = dict(self.__dict__)
        state.pop("_net", None)
        return state

    def _cpu_network(self):
        import torch

        if getattr(self, "_net", None) is None:
            net = self._network(*self.widths_)
            net.load_state_dict({key: torch.as_tensor(value) for key, value in self.weights_.items()})
            self._net = net.eval()
        return self._net

    # -- prediction --------------------------------------------------------------------------------------
    def predict(self, table, months=HORIZONS, sequence=None):
        import torch

        if sequence is None:
            raise ValueError("The lstm recipe needs sequence inputs")
        if tuple(int(m) for m in months) != self.horizons:
            raise ValueError(f"The lstm recipe predicts {self.horizons} only")
        steps, flat = self._inputs(table, sequence)
        net, out = self._cpu_network(), []
        with torch.no_grad():
            for start in range(0, len(flat), 8192):
                part = net(torch.as_tensor(steps[start:start + 8192]), torch.as_tensor(flat[start:start + 8192]))
                out.append(part.numpy())
        return np.concatenate(out) if out else np.zeros((0, len(self.horizons)))
