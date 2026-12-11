"""C++ test frameworks: GoogleTest, Catch2 and CTest (Build Plan, Phase 2)."""

from codeithax.tests_sub.cpp.adapters import Catch2Adapter, CppAdapter, CTestAdapter, GoogleTestAdapter, build_folder

ADAPTERS: tuple[type[CppAdapter], ...] = (GoogleTestAdapter, Catch2Adapter, CTestAdapter)

__all__ = ["ADAPTERS", "CTestAdapter", "Catch2Adapter", "CppAdapter", "GoogleTestAdapter", "build_folder"]
