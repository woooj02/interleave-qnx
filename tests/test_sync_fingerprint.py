"""Check complete-file SHA values at padding and bulk-read boundaries."""
import hashlib
from pathlib import Path
import subprocess
import pytest


@pytest.fixture(scope="module")
def fingerprint_probe(tmp_path_factory):
    build=tmp_path_factory.mktemp("fingerprint")
    source=Path(__file__).resolve().parents[1]/"native/mutex"
    probe=build/"probe.cpp"
    probe.write_text('#include "fingerprint.hpp"\n#include <iostream>\nint main(int n,char**v){if(n!=2)return 2;std::cout<<interleave::mutex_adapter::sha256_file(v[1]);}\n')
    binary=build/"probe"
    subprocess.run(["c++","-std=c++17","-O2","-I",str(source),str(probe),str(source/"fingerprint.cpp"),"-o",str(binary)],check=True,capture_output=True)
    return binary


@pytest.mark.parametrize("size",[0,3,55,56,63,64,65,127,128,65535,65536,65537,1000000])
def test_hash_matches_standard_library_at_boundaries(fingerprint_probe,tmp_path,size):
    data=(bytes(range(251))*(size//251+1))[:size]
    path=tmp_path/"input"
    path.write_bytes(data)
    result=subprocess.run([str(fingerprint_probe),str(path)],capture_output=True,text=True,check=True)
    assert result.stdout==hashlib.sha256(data).hexdigest()
