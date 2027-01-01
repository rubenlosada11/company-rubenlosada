"""Interfaz de la memoria. Consultar, proponer, decidir y escribir son operaciones distintas.

`commit_memory()` es la única que guarda un recuerdo. No recibe el contenido: escribe el de la propuesta, que es
exactamente lo que el usuario ha visto y aprobado. Todas filtran por `user_id`, que pone quien llama a partir del token.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable

from app.agent.memory.models import (
    CommitResult,
    ConsolidationResult,
    Memory,
    MemoryAuditEntry,
    MemoryCategory,
    MemoryDecision,
    MemoryDraft,
    MemoryProposal,
    PendingLookup,
)
from app.agent.memory.policy import carriers_in, find_violations
from app.agent.memory.text import plain, significant_words

# Recuerdos que se muestran en una respuesta.
MAX_RECALLED = 3


class MemoryStorageError(Exception):
    """El almacén ha fallado. El mensaje es solo el tipo de error: nunca el contenido de un recuerdo."""


class PendingProposalExists(Exception):
    """Ya hay una propuesta sin resolver en esa conversación."""


class MemoryFull(Exception):
    """El usuario ya tiene el máximo de recuerdos."""


def _carrier_of(memory: Memory) -> str | None:
    return memory.memory_key.split(":")[1] if memory.category is MemoryCategory.CARRIER_RULE else None


def relevance(memory: Memory, query: str) -> int:
    """Palabras en común entre la consulta y el recuerdo. Nombrar el carrier de una regla cuenta como dos más."""
    subject = memory.memory_key.replace(":", " ").replace("-", " ").replace("_", " ")
    known = significant_words(memory.content) | significant_words(subject)
    score = len(known & significant_words(query))
    carrier = _carrier_of(memory)
    if carrier and carrier in {plain(found.value) for found in carriers_in(query)}:
        score += 2
    return score


def rank(memories: Iterable[Memory], query: str, *, minimum: int, limit: int) -> list[Memory]:
    """Los más relevantes primero y, a igualdad, el aprobado más recientemente."""
    scored = [(relevance(memory, query), memory.approved_at, memory) for memory in memories]
    selected = sorted((item for item in scored if item[0] >= minimum), key=lambda item: item[:2], reverse=True)
    return [memory for _, _, memory in selected[:limit]]


class MemoryStore(ABC):
    # --- Consultar ---

    @abstractmethod
    def list_memories(self, user_id: str) -> list[Memory]:
        """Recuerdos aprobados y vigentes del usuario."""

    def retrieve_memory(self, user_id: str, query: str, limit: int = MAX_RECALLED) -> list[Memory]:
        """Solo los relevantes para la consulta: dos palabras en común, porque una ciudad sola no dice de qué se habla.

        Uno guardado antes de endurecer la política tampoco se devuelve.
        """
        allowed = [memory for memory in self.list_memories(user_id) if not find_violations(memory.content)]
        return rank(allowed, query, minimum=2, limit=limit)

    @abstractmethod
    def get_pending_proposal(self, user_id: str, conversation_id: str) -> PendingLookup:
        """La propuesta sin resolver de la conversación. Si ha caducado, la cierra y la devuelve en `expired`."""

    @abstractmethod
    def was_rejected(self, user_id: str, category: MemoryCategory, content: str, evidence: str) -> bool:
        """El usuario rechazó hace poco guardar eso mismo. `evidence`: lo que ha escrito ahora."""

    @abstractmethod
    def get_memory_audit(self, user_id: str, limit: int = 100) -> list[MemoryAuditEntry]:
        """Registro del usuario, de lo más antiguo a lo más reciente (las últimas `limit` líneas)."""

    # --- Proponer y decidir: no tocan los recuerdos ---

    @abstractmethod
    def propose_memory(
        self, user_id: str, conversation_id: str, trace_id: str, draft: MemoryDraft
    ) -> MemoryProposal:
        """Registra una propuesta pendiente. `PendingProposalExists` o `MemoryFull` si no se puede."""

    @abstractmethod
    def record_blocked(self, user_id: str, conversation_id: str, trace_id: str, reasons: list[str]) -> None:
        """Deja constancia de que la política ha impedido una propuesta, sin su contenido."""

    @abstractmethod
    def resolve_proposal(self, decision: MemoryDecision, revised: MemoryDraft | None = None) -> MemoryProposal | None:
        """Cierra la propuesta **sin guardar nada**. Con `revised` (una edición), abre la nueva versión y la devuelve."""

    # --- Escribir ---

    @abstractmethod
    def commit_memory(self, decision: MemoryDecision) -> CommitResult:
        """Guarda la propuesta aprobada. Exige una decisión `APPROVE` de su dueño y es idempotente."""

    @abstractmethod
    def delete_memory(self, user_id: str, memory_id: str) -> bool:
        """Borra un recuerdo a petición de su dueño. El registro de auditoría se conserva."""

    @abstractmethod
    def consolidate_memory(self, user_id: str) -> ConsolidationResult:
        """Limpieza: cierra propuestas caducadas, olvida recuerdos caducados y quita duplicados."""
