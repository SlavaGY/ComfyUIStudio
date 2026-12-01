"""Checkpoint each completed phase. Layout errors do not stop the other pages."""

import copy

from comfyui_studio.errors import ComfyUIError

from .errors import BatchError, Cancelled, LayoutError, PageError
from .rendering import prepare_layouts, render_page, save_image


def process(project, indexes, action, settings, model, cleaner, cancel, progress, page_changed=None):
    phases = ("recognize", "translate", "render") if action == "all" else (action,)
    total = len(indexes) * len(phases)
    done = 0
    failures = []

    def checkpoint(index):
        project.save()
        if page_changed:
            page_changed(index, copy.deepcopy(project.pages[index]))

    for phase in phases:
        for index in indexes:
            if cancel.is_set():
                raise Cancelled("Обработка остановлена. Прогресс сохранён.")
            page = project.pages[index]
            progress(done, total, index, phase)
            done += 1
            # Automatic processing resumes; explicit phase buttons rerun that phase.
            stage = page["stage"]
            render_settings = {key: settings[key] for key in ("font", "cleanup", "model", "encoder", "vae")}
            translation_settings = {key: settings[key] for key in ("language", "glossary")}
            if (action == "all" and stage in {"translated", "ready"}
                    and page.get("translation_settings", translation_settings) != translation_settings):
                page["stage"] = stage = "recognized"
            if action == "all" and (
                phase == "recognize" and stage != "pending"
                or phase == "translate" and stage in {"translated", "ready"}
                or phase == "render" and stage == "ready" and page.get("render_settings") == render_settings
            ):
                continue
            try:
                if hasattr(model, "diagnostic_context"):
                    model.diagnostic_context = {"page": index + 1, "filename": page["name"], "phase": phase}
                if phase == "recognize":
                    blocks = model.recognize(settings["ocr_model"], project.image(index), settings["direction"])
                    if cancel.is_set():
                        raise Cancelled("Обработка остановлена.")
                    page.update(blocks=blocks, stage="recognized", error="")
                elif phase == "translate":
                    if stage == "pending":
                        raise ValueError("Сначала распознайте страницу.")
                    context = "\n".join(b["target"] for b in project.pages[index - 1]["blocks"]) if index else ""
                    blocks = model.translate(settings["translation_model"], page["blocks"],
                                              settings["language"], settings["glossary"], context)
                    if cancel.is_set():
                        raise Cancelled("Обработка остановлена.")
                    page.update(blocks=blocks, stage="translated", error="", translation_settings=translation_settings)
                elif phase == "render":
                    if stage not in {"translated", "ready"}:
                        raise ValueError("Сначала переведите страницу (страницы без текста тоже проходят этап перевода).")
                    if page["blocks"]:
                        image = project.image(index)
                        # Validate every block before spending GPU time or drawing.
                        layouts = prepare_layouts(image, page["blocks"], settings["font"], cancel)
                        cleaned = cleaner.clean(image) if settings["cleanup"] == "klein" else None
                        if cancel.is_set():
                            raise Cancelled("Обработка остановлена.")
                        result = render_page(image, page["blocks"], settings["font"], cleaned, cancel, layouts)
                        save_image(result, project.output(index))
                    page.update(stage="ready", error="", render_settings=render_settings)
                else:
                    raise ValueError("Неизвестный этап обработки.")
                page.pop("error_details", None)
                checkpoint(index)
            except LayoutError as error:
                failure = PageError(index, page["name"], phase, error.issues)
                page.update(stage="translated", error=str(failure), error_details=failure.details())
                failures.append(failure)
                checkpoint(index)
            except (OSError, ValueError, RuntimeError, ComfyUIError) as error:
                error.page_index = index
                page["error"] = str(error)
                page["error_details"] = PageError(index, page["name"], phase, [{"reason": str(error)}]).details()
                checkpoint(index)
                raise
    progress(total, total, indexes[-1], "done")
    if failures:
        raise BatchError(failures)


def inspect_saved_errors(project):
    """Recover block details for errors saved by older Studio versions, off-thread."""
    family = project.data.get("settings", {}).get("font", "Segoe UI")
    for index, page in enumerate(project.pages):
        if page.get("error") and not page.get("error_details") and page["stage"] in {"translated", "ready"}:
            try:
                prepare_layouts(project.image(index), page["blocks"], family)
            except LayoutError as error:
                failure = PageError(index, page["name"], "render", error.issues)
                page.update(error=str(failure), error_details=failure.details())
    return project
