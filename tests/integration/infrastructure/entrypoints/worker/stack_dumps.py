import faulthandler
import signal
from typing import Final

# A real-time signal, which neither Celery nor billiard handles: in the children, billiard replaces the handlers of the
# usual ones, `SIGABRT` included
STACKS_SIGNAL: Final[int] = signal.SIGRTMIN

# At import: the test workers load this module before they fork, so their children inherit the handler
faulthandler.register(STACKS_SIGNAL, all_threads=True)
