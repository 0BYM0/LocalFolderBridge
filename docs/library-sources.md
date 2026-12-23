# Library sources for the Windows builds

The two Windows downloads include `licenses/LocalFolderBridge-library-sources.zip`. The same ZIP is available from the [release page](https://github.com/0BYM0/LocalFolderBridge/releases/tag/v0.1.0). It is for people who want to inspect or change the libraries. Normal use needs no compiler.

## libiconv and libcharset

Both applications use the GNU libiconv 1.18 shared libraries through the OCR wheel. The library code is © Free Software Foundation, Inc. and other contributors. The libraries are distributed under the GNU Lesser General Public License 2.1 or later. See `COPYING.LIB` in the ZIP and the headers in the source. You may modify the application for your own use and reverse engineer it to debug those modifications. You can replace both DLLs with interface-compatible versions. The application does not pin their hashes at run time.

The ZIP contains the unmodified [GNU source archive](https://ftp.gnu.org/gnu/libiconv/libiconv-1.18.tar.gz), the [conda-forge recipe and patches](https://github.com/conda-forge/libiconv-feedstock/tree/c7fdcb1b68d6579a08d0c5dc5f34cbbf38780538), LuaDist notices and a copy of [delvewheel source](https://pypi.org/project/delvewheel/1.13.2/). The full GNU archive also contains programs with different licenses. The Windows applications use the two libraries, without the GNU command-line program.

The original libraries come from `win-64/libiconv-1.18-hc1393d2_3.conda`. The Windows wheel for tesserocr 2.13.0 uses private DLL names and points the iconv import at the renamed charset DLL. We redistribute these two wheel files unchanged. The helper sets the output names at link time so that a rebuild needs no post-link rename. It does not promise an identical binary.

1. Extract the library ZIP into a short, user-owned path. Use Python 3.12, CMake 3.31 and Ninja. For the original recipe use an x64 Native Tools command prompt with the MSVC C compiler and Windows SDK. Alternatively, put the x64 UCRT build of [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261215) on the current shell’s search path and run `set CC=x86_64-w64-mingw32-clang` in Command Prompt before configuring.
2. In the extracted folder, run `py -3.12 rebuild_iconv.py work`. The helper verifies the source, applies the three Windows build patches and prepares the DLL names. Edit the source under `work/libiconv-1.18` as desired.
3. Run `py -3.12 rebuild_iconv.py work --build`. Back up the installed DLLs. Close the application and replace both files in `_internal/tesserocr.libs` with the files printed by the helper.

```text
charset-4983c202d0424ad6e271741fb9453b7a.dll
iconv-c2d775a215adb752cf5ad8784a130aa6.dll
```

4. Start the application with `--self-test` and check OCR. Restore the backups if the new library has incompatible exports or dependencies.

## Public Suffix List

`public_suffix_list.dat` is the source data for the list embedded in libpsl 0.23.1. The file comes from [the upstream release](https://github.com/rockdaboot/libpsl/releases/tag/0.23.1). It is covered by MPL 2.0. The ZIP includes `MPL-2.0.txt`. The license on the rest of the application does not limit your rights to this data.

## 中文说明

两个程序的 `licenses` 目录都附有同一份源码包，GitHub 发布页也可单独下载。日常使用无需编译。压缩包内的 `SHA256SUMS.txt` 用于核对各文件。

OCR 依赖 GNU libiconv 1.18 和 libcharset 动态库，适用 LGPL 2.1 或更高版本，全文见 `COPYING.LIB`。你可以为自己使用而修改程序、为调试这些修改进行逆向工程，也可以换用接口兼容的库。程序运行时不会锁定这两个库的哈希值。

如需自行编译，请将源码包解压到短路径，用带 MSVC 和 Windows SDK 的 x64 本机工具命令提示符，准备 Python 3.12、CMake 3.31 和 Ninja。也可按上文选用 LLVM-MinGW，编译前在命令提示符中设置 `set CC=x86_64-w64-mingw32-clang`。依次执行上面的两条命令。第一次会解包并应用 Windows 补丁，可在两次命令之间修改源码。关闭程序、备份原库，再用新生成的两个 DLL 替换 `_internal/tesserocr.libs` 中的同名文件。用 `--self-test` 验证 OCR。恢复时换回原库即可。

`public_suffix_list.dat` 是 libpsl 的内置公共后缀列表对应的源数据。该文件适用 MPL 2.0，许可全文见 `MPL-2.0.txt`。
