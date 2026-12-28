CXX ?= c++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wpedantic -pthread
RUNTIME := runtime/build
SOURCES := runtime/verify.cpp runtime/execute.cpp
.PHONY: all runtime test native-tests clean
all: runtime
runtime: $(RUNTIME)/vvm
$(RUNTIME):
	mkdir -p $(RUNTIME)
$(RUNTIME)/vvm: runtime/main.cpp runtime/register_vm.hpp runtime/sandbox.hpp $(SOURCES) runtime/vvm.hpp runtime/record_value.hpp runtime/parallel.hpp runtime/data.hpp runtime/packed_kernels.hpp runtime/paged_data.hpp runtime/simd.hpp runtime/columnar.hpp runtime/fast_codec.hpp runtime/float_text.hpp runtime/numeric.hpp runtime/work_pool.hpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/main.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@
$(RUNTIME)/test_verify: runtime/test_verify.cpp runtime/verify.cpp runtime/vvm.hpp runtime/float_text.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_verify.cpp runtime/verify.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_execute: runtime/test_execute.cpp $(SOURCES) runtime/vvm.hpp runtime/record_value.hpp runtime/parallel.hpp runtime/data.hpp runtime/packed_kernels.hpp runtime/paged_data.hpp runtime/simd.hpp runtime/columnar.hpp runtime/fast_codec.hpp runtime/float_text.hpp runtime/numeric.hpp runtime/work_pool.hpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_execute.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@
$(RUNTIME)/test_parallel: runtime/test_parallel.cpp runtime/parallel.hpp runtime/work_pool.hpp runtime/vvm.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_parallel.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_memory: runtime/test_memory.cpp runtime/memory.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_memory.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_packed_kernels: runtime/test_packed_kernels.cpp runtime/packed_kernels.hpp runtime/data.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_packed_kernels.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_paged_data: runtime/test_paged_data.cpp runtime/paged_data.hpp runtime/data.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_paged_data.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_columnar: runtime/test_columnar.cpp runtime/columnar.hpp runtime/data.hpp runtime/packed_kernels.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_columnar.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_fast_codec: runtime/test_fast_codec.cpp runtime/fast_codec.hpp runtime/data.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_fast_codec.cpp -lz -lzstd $(LDFLAGS) -o $@
$(RUNTIME)/test_compact_text: runtime/test_compact_text.cpp runtime/compact_text.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_compact_text.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_simd: runtime/test_simd.cpp runtime/simd.hpp runtime/packed_kernels.hpp runtime/data.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_simd.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_simd_scalar: runtime/test_simd.cpp runtime/simd.hpp runtime/packed_kernels.hpp runtime/data.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DVANTA_DISABLE_SIMD runtime/test_simd.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_work_pool: runtime/test_work_pool.cpp runtime/work_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_work_pool.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_parallel_packed: runtime/test_parallel_packed.cpp runtime/parallel_packed.hpp runtime/work_pool.hpp runtime/simd.hpp runtime/packed_kernels.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_parallel_packed.cpp -lz $(LDFLAGS) -o $@
$(RUNTIME)/test_tls_transport: runtime/test_tls_transport.cpp runtime/tls_transport.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_tls_transport.cpp -lssl -lcrypto $(LDFLAGS) -o $@
$(RUNTIME)/test_sandbox: runtime/test_sandbox.cpp runtime/sandbox.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_sandbox.cpp $(LDFLAGS) -o $@
$(RUNTIME)/test_task_scope: runtime/test_task_scope.cpp runtime/task_scope.hpp $(SOURCES) runtime/vvm.hpp runtime/record_value.hpp runtime/parallel.hpp runtime/data.hpp runtime/packed_kernels.hpp runtime/paged_data.hpp runtime/simd.hpp runtime/columnar.hpp runtime/fast_codec.hpp runtime/float_text.hpp runtime/numeric.hpp runtime/work_pool.hpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_task_scope.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@
$(RUNTIME)/test_register_vm: runtime/test_register_vm.cpp runtime/register_vm.hpp $(SOURCES) runtime/vvm.hpp runtime/record_value.hpp runtime/parallel.hpp runtime/data.hpp runtime/packed_kernels.hpp runtime/paged_data.hpp runtime/simd.hpp runtime/columnar.hpp runtime/fast_codec.hpp runtime/float_text.hpp runtime/numeric.hpp runtime/work_pool.hpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_register_vm.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@
$(RUNTIME)/test_async_pool: runtime/test_async_pool.cpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_async_pool.cpp $(LDFLAGS) -o $@
native-tests: $(RUNTIME)/test_async_pool $(RUNTIME)/test_register_vm $(RUNTIME)/test_task_scope $(RUNTIME)/test_float_portable $(RUNTIME)/test_verify $(RUNTIME)/test_execute $(RUNTIME)/test_parallel $(RUNTIME)/test_memory $(RUNTIME)/test_packed_kernels $(RUNTIME)/test_paged_data $(RUNTIME)/test_columnar $(RUNTIME)/test_fast_codec $(RUNTIME)/test_compact_text $(RUNTIME)/test_simd $(RUNTIME)/test_simd_scalar $(RUNTIME)/test_work_pool $(RUNTIME)/test_parallel_packed $(RUNTIME)/test_tls_transport $(RUNTIME)/test_sandbox
	$(RUNTIME)/test_float_portable
	$(RUNTIME)/test_verify
	$(RUNTIME)/test_execute
	$(RUNTIME)/test_parallel
	$(RUNTIME)/test_memory
	$(RUNTIME)/test_packed_kernels
	$(RUNTIME)/test_paged_data
	$(RUNTIME)/test_columnar
	$(RUNTIME)/test_fast_codec
	$(RUNTIME)/test_compact_text
	$(RUNTIME)/test_simd
	$(RUNTIME)/test_simd_scalar
	$(RUNTIME)/test_work_pool
	$(RUNTIME)/test_parallel_packed
	$(RUNTIME)/test_tls_transport
	$(RUNTIME)/test_sandbox
	$(RUNTIME)/test_task_scope
	$(RUNTIME)/test_async_pool
	$(RUNTIME)/test_register_vm
test: runtime native-tests embed $(RUNTIME)/test_embed
	$(RUNTIME)/test_embed
	python3 -m unittest discover -s tests -v
clean:
	rm -rf $(RUNTIME)

# Host SDK (Unix shared library; Windows ABI port remains future work).
ifeq ($(shell uname -s),Darwin)
EMBED_LIB := $(RUNTIME)/libvanta_embed.dylib
EMBED_FLAG := -dynamiclib
else
EMBED_LIB := $(RUNTIME)/libvanta_embed.so
EMBED_FLAG := -shared
endif
.PHONY: embed
embed: $(EMBED_LIB)
$(EMBED_LIB): runtime/embed.cpp runtime/embed.h runtime/register_vm.hpp $(SOURCES) runtime/vvm.hpp runtime/record_value.hpp runtime/float_text.hpp runtime/numeric.hpp runtime/data.hpp runtime/fast_codec.hpp runtime/paged_data.hpp runtime/parallel.hpp runtime/work_pool.hpp runtime/async_pool.hpp runtime/packed_kernels.hpp runtime/simd.hpp runtime/columnar.hpp runtime/parallel_packed.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -fPIC -fvisibility=hidden $(EMBED_FLAG) runtime/embed.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@

$(RUNTIME)/test_embed: runtime/test_embed.c runtime/embed.h $(EMBED_LIB)
	$(CC) -std=c11 $(CPPFLAGS) runtime/test_embed.c -L$(RUNTIME) -lvanta_embed -Wl,-rpath,$(CURDIR)/$(RUNTIME) $(LDFLAGS) -o $@

$(RUNTIME)/test_float_portable: runtime/test_float_portable.cpp runtime/float_text.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DVANTA_PORTABLE_FLOAT runtime/test_float_portable.cpp $(LDFLAGS) -o $@

.PHONY: portability-regression
portability-regression: $(RUNTIME)/test_float_portable
	$(RUNTIME)/test_float_portable
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DMAX_INPUT=1024 -DVANTA_PORTABLE_FLOAT runtime/test_verify.cpp runtime/verify.cpp $(LDFLAGS) -o $(RUNTIME)/test_verify_portable
	$(RUNTIME)/test_verify_portable

.PHONY: mutation-test
$(RUNTIME)/test_mutation: runtime/test_mutation.cpp runtime/fuzz_execute.cpp $(SOURCES) runtime/vvm.hpp runtime/async_pool.hpp | $(RUNTIME)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) runtime/test_mutation.cpp runtime/fuzz_execute.cpp $(SOURCES) -lz -lzstd $(LDFLAGS) -o $@
mutation-test: $(RUNTIME)/test_mutation
	$(RUNTIME)/test_mutation tests/fuzz_corpus/* tests/fixtures/rc2/*.vbc
test: mutation-test

# Developer preview: one native stack engine, no silent skips of preview checks.
.PHONY: rules-preview-test
rules-preview-test: embed $(RUNTIME)/test_embed
	$(RUNTIME)/test_embed
	python3 -m unittest discover -s tests -p 'test_rules_preview.py' -v
	python3 -m unittest discover -s tests -p 'test_embed_v8.py' -v
	python3 -m examples.rules_preview
