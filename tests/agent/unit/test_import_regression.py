import importlib


def test_confidence_import_no_cycle() -> None:
    module = importlib.import_module("app.application.confidence")
    assert hasattr(module, "ConfidenceScorer")


def test_infrastructure_lazy_exports_available() -> None:
    infra = importlib.import_module("app.infrastructure")
    assert callable(infra.build_container)
    assert infra.ServiceContainer.__name__ == "ServiceContainer"


def test_import_order_reverse_no_cycle() -> None:
    importlib.import_module("app.infrastructure")
    module = importlib.import_module("app.application.confidence")
    assert hasattr(module, "ConfidenceScorer")
