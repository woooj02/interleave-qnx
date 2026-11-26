"""Verify caller classification without invoking a loader from hook paths."""
from pathlib import Path
import subprocess


def test_executable_runtime_and_unknown_library_are_distinct(tmp_path):
    source = Path(__file__).resolve().parents[1] / "native/mutex"
    unknown = tmp_path / "unknown.c"
    unknown.write_text("void other_application_library(void){}\n")
    subprocess.run(["cc", "-shared", "-fPIC", str(unknown), "-o", str(tmp_path / "libunknown.so")], check=True, capture_output=True)
    library = tmp_path / "libscope.so"
    subprocess.run(["cc", "-std=c11", "-shared", "-fPIC", str(source / "code_scope.c"), "-ldl", "-o", str(library)], check=True, capture_output=True)
    probe = tmp_path / "probe.c"
    probe.write_text('''#include "code_scope.h"
#include <stdlib.h>
#include <stdio.h>
void other_application_library(void);
static int application_data;
void application(void){}
int main(int n,char**v){
  if(im_scope_initialize(v[0]))return 2;
  printf("%d %d %d %d\\n",im_scope_kind(application),im_scope_kind(malloc),
    im_scope_kind(other_application_library),im_scope_kind(im_scope_initialize));
  int stack=0;void* heap=malloc(16);
  printf("%d %d %d %d\\n",im_scope_runtime_storage(stdout,sizeof(*stdout)),
    im_scope_runtime_storage(&application_data,sizeof(application_data)),
    im_scope_runtime_storage(&stack,sizeof(stack)),im_scope_runtime_storage(heap,16));
  free(heap);return 0;
}''')
    executable = tmp_path / "probe"
    subprocess.run(["cc", "-I", str(source), str(probe), "-L", str(tmp_path), "-lunknown", "-lscope",
                    "-Wl,-rpath," + str(tmp_path), "-o", str(executable)], check=True, capture_output=True)
    result = subprocess.run([str(executable)], check=True, text=True, capture_output=True)
    assert result.stdout.splitlines() == ["2 1 0 0", "1 0 0 0"]
