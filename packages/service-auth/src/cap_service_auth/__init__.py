"""Service-to-service authentication with Keycloak client-credentials tokens (WP-SEC-002)."""

from cap_service_auth.actor_context import (
    ActorContextSigner,
    ActorContextVerifier,
    VerifiedActorContext,
)
from cap_service_auth.credentials import ClientCredentialsProvider, CredentialError
from cap_service_auth.verifier import (
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
    bearer_token,
)

__all__ = [
    "ClientCredentialsProvider",
    "CredentialError",
    "ActorContextSigner",
    "ActorContextVerifier",
    "VerifiedActorContext",
    "JwksKeySource",
    "ServiceAuthError",
    "ServicePrincipal",
    "ServiceTokenVerifier",
    "bearer_token",
]
