"""Operator-owned synthetic rules example; run from root with python -m examples.rules_preview."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from vanta.embed import Limits, Program

RULE = Path(__file__).with_suffix('.vanta')
ENTRYPOINT = 'reviewRoute'
LIMITS = Limits(steps=1000, allocation_bytes=2 * 1024 * 1024,
                output_bytes=128, frame_depth=8, stack_items=128,
                list_items=64, string_bytes=128)
TIMEOUT_MS = 100
_ROUTES = {0: 'READY_FOR_REVIEW', 1: 'MISSING_INFORMATION', 2: 'MANUAL_REVIEW'}


@dataclass(frozen=True, slots=True)
class ReviewInput:
    documents_complete: bool
    verification_complete: bool
    has_discrepancy: bool

    def __post_init__(self):
        if any(type(value) is not bool for value in (
            self.documents_complete, self.verification_complete, self.has_discrepancy
        )):
            raise TypeError('review inputs must be booleans')


@dataclass(frozen=True, slots=True)
class ReviewResult:
    route: str
    policy_sha256: str


class ReviewPolicy:
    """Compile once, verify natively, reuse. Only load approved local source."""

    def __init__(self, source_path: Path = RULE):
        # Path is supplied by trusted operator configuration, never a request.
        with Path(source_path).open('rb') as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError('policy source exceeds 256 KiB')
        self._digest = sha256(raw).hexdigest()
        self._program = Program.compile(raw.decode('utf-8'), engine='stack')

    def evaluate(self, request: ReviewInput) -> ReviewResult:
        if type(request) is not ReviewInput:
            raise TypeError('expected validated ReviewInput')
        result = self._program.invoke(
            ENTRYPOINT, request.documents_complete, request.verification_complete,
            request.has_discrepancy, limits=LIMITS, timeout_ms=TIMEOUT_MS,
        )
        # Never decode a failed invocation, unexpected type, route, or guest output.
        if result.stdout or type(result.value) is not int or result.value not in _ROUTES:
            raise RuntimeError('policy returned an unexpected result or output')
        return ReviewResult(_ROUTES[result.value], self._digest)

    def close(self):
        self._program.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


if __name__ == '__main__':
    with ReviewPolicy() as policy:
        for request in (ReviewInput(True, True, False),
                        ReviewInput(False, True, False),
                        ReviewInput(True, True, True)):
            print(policy.evaluate(request).route)
