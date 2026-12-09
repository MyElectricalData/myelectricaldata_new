from __future__ import annotations
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any
from sqlalchemy import JSON, String, Boolean, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base, TimestampMixin, TZDateTime

if TYPE_CHECKING:
    from .role import Role
    from .pdl import PDL
    from .token import Token


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # Indexed (MED-156): API-key auth looks the secret up directly instead of scanning every user.
    client_secret: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # Kept for backward compatibility
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    debug_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    admin_data_sharing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    admin_data_sharing_enabled_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    enedis_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    role_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("roles.id"), nullable=True)
    # Période d'analyse du client local (MED-38) : {"preset": ..., "custom_date": {"day", "month"} | None}.
    # NULL = rien d'enregistré : les exports HA et MQTT restent en année civile (compatibilité)
    analysis_period: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True, default=None)

    # Relations
    role: Mapped["Role"] = relationship("Role", back_populates="users")
    pdls: Mapped[list["PDL"]] = relationship("PDL", back_populates="user", cascade="all, delete-orphan")
    tokens: Mapped[list["Token"]] = relationship("Token", back_populates="user", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<User(id={self.id}, email={self.email})>"
