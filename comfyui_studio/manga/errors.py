"""Structured errors retain page/block coordinates across the worker boundary."""


class Cancelled(RuntimeError):
    pass


class LayoutError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        first = issues[0]
        super().__init__(f"Блок {first['block_index'] + 1}: {first['reason']}")


class PageError(RuntimeError):
    def __init__(self, page_index, filename, phase, issues):
        self.page_index, self.filename, self.phase, self.issues = page_index, filename, phase, issues
        first = issues[0]
        block = first.get("block_index")
        location = f"Страница {page_index + 1}" + (f", блок {block + 1}" if block is not None else "")
        message = f"{location}: {first['reason']}"
        if "width" in first:
            message += f"\nРамка: {first['width']:g} × {first['height']:g} пикселей."
        if first.get("source"):
            message += f"\nОригинал: {first['source'][:200]}"
        if first.get("target"):
            message += f"\nПеревод: {first['target'][:200]}"
        super().__init__(message)

    def details(self):
        return {"page_index": self.page_index, "filename": self.filename,
                "phase": self.phase, "issues": self.issues}


class BatchError(RuntimeError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__(f"Требуют исправления страниц: {len(errors)}. Остальные результаты сохранены.\n{errors[0]}")
