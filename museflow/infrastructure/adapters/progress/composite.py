from museflow.application.outputs.progress import ProgressEvent
from museflow.application.ports.progress import ProgressPort


class CompositeProgressAdapter(ProgressPort):
    """Hands each event to several displays, one after the other."""

    def __init__(self, adapters: list[ProgressPort]) -> None:
        self._adapters = adapters

    async def publish(self, event: ProgressEvent) -> None:
        for adapter in self._adapters:
            await adapter.publish(event)
