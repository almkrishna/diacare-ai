"""Landing page, About, and the Model and evidence page."""
from __future__ import annotations

import json

from flask import Blueprint, abort, g, jsonify, redirect, render_template, send_file, url_for

from .. import config
from ..security import home_endpoint, login_required
from ..services import charts
from ..services.clinical import thresholds
from ..services.ml_model import ModelNotAvailable, get_model

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    if g.user:
        return redirect(url_for(home_endpoint(g.user["role"])))
    return redirect(url_for("auth.login"))


@bp.route("/about")
def about():
    return render_template("about.html", thresholds=thresholds())


@bp.route("/api/ping")
def ping():
    """Lets the Android app check that an address really is a DiaCare AI server. It reveals nothing else."""
    return jsonify(app=config.APP_NAME, version=config.APP_VERSION)


@bp.route("/app/DiaCare_AI.apk")
def app_download():
    """The Android app, so that a phone on the same network can fetch it from this computer."""
    if not config.APK_PATH.is_file():
        abort(404)
    return send_file(config.APK_PATH, mimetype="application/vnd.android.package-archive",
                     as_attachment=True, download_name="DiaCare_AI.apk")


@bp.route("/model")
@login_required
def model():
    try:
        spec = get_model(config.MODEL_PATH).spec
    except ModelNotAvailable as exc:
        return render_template("model.html", model=None, problem=str(exc))
    evaluation = None
    try:
        with open(config.EVALUATION_PATH, encoding="utf-8") as fh:
            evaluation = json.load(fh)
    except (OSError, ValueError):
        pass

    figures = {}
    if evaluation:
        figures["comparison"] = charts.bars(
            [{"label": m["name"], "value": round(m["auc_mean"], 3), "emphasis": m["key"] == "logreg",
              "note": f"standard deviation {m['auc_std']:.3f} across 5 folds"}
             for m in sorted(evaluation["nested_cv"], key=lambda m: m["auc_mean"], reverse=True)],
            name="ROC-AUC (nested cross-validation)", digits=3, max_value=1.0, label_title="Model family")
        roc = evaluation["test"]["roc"]
        figures["roc"] = charts.line(
            roc["fpr"], [{"name": "Deployed model", "values": roc["tpr"]},
                         {"name": "No skill (chance)", "values": roc["fpr"], "muted": True}],
            x_kind="number", digits=2, y_min=0, y_max=1, x_title="False-positive rate",
            table={"head": ["False-positive rate", "True-positive rate (sensitivity)"],
                   "rows": [[f"{f:.2f}", f"{t:.2f}"] for f, t in zip(roc["fpr"], roc["tpr"])]})
        figures["coefficients"] = charts.diverging(
            [{"label": c["label"], "value": round(c["coef"], 3)} for c in evaluation["coefficients"]],
            positive="Raises the score", negative="Lowers the score", digits=2)
        figures["missing"] = charts.bars(
            [{"label": f["label"], "value": f["missing_pct"]}
             for f in sorted(evaluation["eda"], key=lambda f: f["missing_pct"], reverse=True) if f["missing"]],
            name="Share of rows with no value", unit="%", digits=1, max_value=100, label_title="Measurement")
    return render_template("model.html", model=spec, evaluation=evaluation, figures=figures, problem=None)
