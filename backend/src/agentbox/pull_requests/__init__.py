"""Task-scoped pull requests, independent of the Work Graph ship implementation."""


class PrError(ValueError):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status
        super().__init__(f'{code}: {message}')
