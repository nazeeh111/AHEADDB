"""Typed synchronous SDK. Read failures are explicit and writes carry caller keys."""
from __future__ import annotations

from types import TracebackType
from urllib.parse import quote, urlsplit

import httpx

from ..spec import digest
from .contracts import (
    Answer,
    Bootstrap,
    CommitReceipt,
    CommitRequest,
    Edit,
    EditReceipt,
    EvaluationReport,
    EvaluationRequest,
    GroupAnswer,
    GroupRead,
    ModelReceipt,
    ModelRecipe,
    Status,
    ViewDefinition,
    ViewReceipt,
)
from .store import Conflict, Unavailable


class Client:
    def __init__(self, base_url: str = "http://127.0.0.1:8790", *, timeout: float = 10,
                 transport: httpx.BaseTransport | None = None):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
                or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            raise ValueError("Live v1 client requires a local HTTP origin")
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport,
                                  trust_env=False, follow_redirects=False)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise Unavailable("Live service unreachable; source coverage is unknown") from exc
        if response.status_code == 409 and path in {"/v1/source/commit", "/v1/view-groups/read"}:
            raise Conflict("Check the source identity, edit contents and retained receipt history")
        if response.status_code == 503:
            message = "Live service unavailable; source coverage is unknown"
            try:
                body = response.json()
            except ValueError:
                body = None
            if isinstance(body, dict) and isinstance(body.get("detail"), str) and body["detail"]:
                message = body["detail"]
            raise Unavailable(message)
        response.raise_for_status()
        return response.json()

    def read(self, name: str, *, generation: str | None = None, max_age_seconds: float | None = None,
             allow_stale: bool = False) -> Answer:
        params: dict = {"allow_stale": str(allow_stale).lower()}
        if generation is not None:
            params["generation"] = generation
        if max_age_seconds is not None:
            params["max_age_seconds"] = max_age_seconds
        return Answer.model_validate(self._request("GET", f"/v1/views/{quote(name, safe='')}", params=params))

    def read_group(self, names: tuple[str, ...] | list[str], *, generation: str | None = None,
                   max_age_seconds: float | None = None, allow_stale: bool = False,
                   after: CommitReceipt | None = None) -> GroupAnswer:
        """Require one publication, optionally covering a particular committed edit."""
        query = GroupRead.model_validate({"names": names, "generation": generation, "after": after,
                                          "max_age_seconds": max_age_seconds, "allow_stale": allow_stale})
        group = GroupAnswer.model_validate(self._request("POST", "/v1/view-groups/read",
                                                         json=query.model_dump(mode="json", exclude_none=True)))
        if set(group.answers) != set(query.names) or (generation is not None and group.generation != generation):
            raise Unavailable("Live service returned a different group than requested")
        for answer in group.answers.values():
            coverage = answer.coverage
            if query.after is not None and (coverage.source_id != query.after.source_id
                                            or not query.after.revision <= coverage.revision <= coverage.current_revision):
                raise Unavailable("Returned publication does not cover the required edit")
            if not allow_stale and coverage.state != "fresh":
                raise Unavailable("Returned publication lacks current coverage")
        return group

    def bootstrap(self, source: Bootstrap) -> int:
        return EditReceipt.model_validate(self._request("POST", "/v1/source/bootstrap",
                                                        json=source.model_dump(mode="json", by_alias=True))).revision

    def evaluate(self, request: EvaluationRequest) -> EvaluationReport:
        return EvaluationReport.model_validate(self._request("POST", "/v1/evaluations", json=request.model_dump(mode="json")))

    def edit(self, edit: Edit) -> int:
        return EditReceipt.model_validate(self._request("POST", "/v1/source/edits", json=edit.model_dump(mode="json"))).revision

    def commit(self, edit: Edit, *, source_id: str) -> CommitReceipt:
        """Apply an edit once at the expected source. Retry with identical edit and source."""
        # Keep the submitted scalar types intact, including integer vs float.
        body = CommitRequest(edit=edit, source_id=source_id).model_dump()
        expected = digest(body["edit"])
        receipt = CommitReceipt.model_validate(self._request("POST", "/v1/source/commit", json=body))
        if receipt.source_id != source_id or receipt.edit_sha256 != expected:
            raise Unavailable("The returned receipt does not match the submitted edit")
        return receipt

    def register_model(self, recipe: ModelRecipe) -> str:
        return ModelReceipt.model_validate(self._request("POST", "/v1/models", json=recipe.model_dump(mode="json"))).model_id

    def publish_view(self, definition: ViewDefinition) -> str:
        return ViewReceipt.model_validate(self._request("POST", "/v1/views", json=definition.model_dump(mode="json"))).view_name

    def status_typed(self) -> Status:
        return Status.model_validate(self._request("GET", "/v1/status"))

    def status(self) -> dict:
        return self.status_typed().model_dump(mode="json")

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.close()
