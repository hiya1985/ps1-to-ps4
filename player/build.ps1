# Builds the ps1-to-ps4 PS4 player (eboot.bin) with the OpenOrbis toolchain.
# The player = PCSX ReARMed (libretro core, GPL-2.0) + a small PS4 libretro frontend (src/).
# Output: player\out\  (eboot.bin, sce_module\*, sce_sys\about\right.sprx) - the "donor" that
# ps1-to-ps4 packs together with each game into its own PKG.
#
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1 [-Clean] [-CoreOnly] [-Jobs 8]
param([switch]$Clean, [switch]$CoreOnly, [int]$Jobs = [Environment]::ProcessorCount)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$TC = $env:OO_PS4_TOOLCHAIN
if (-not $TC -or -not (Test-Path "$TC\link.x")) { throw "Set OO_PS4_TOOLCHAIN to the OpenOrbis toolchain folder" }
foreach ($t in "clang", "ld.lld") {
    if (-not (Get-Command $t -ErrorAction SilentlyContinue)) { throw "$t not found. Install LLVM and add it to PATH." }
}
$BIN = "$TC\bin\windows"
$env:DOTNET_ROLL_FORWARD = "Major"
$CORE = (Resolve-Path "..\third_party\pcsx_rearmed").Path

if ($Clean) { Remove-Item -Recurse -Force build, out -ErrorAction SilentlyContinue; Write-Host "Cleaned."; return }

# --- revision.h (normally made by the core's Makefile) ---
$rev = (git -C $CORE describe --always 2>$null); if (-not $rev) { $rev = "unknown" }
Set-Content -Encoding ascii "$CORE\include\revision.h" "#define REV `"$rev`""

$MINIZ = "deps\libchdr\deps\miniz-3.1.2"
$base = @("--target=x86_64-pc-freebsd12-elf", "-fPIC", "-funwind-tables", "-O3", "-ffast-math",
          "-march=btver2",                       # PS4 CPU (AMD Jaguar): SSE4.2/AVX
          "-isysroot", $TC, "-isystem", "$TC\include",
          "-w", "-DNDEBUG")
# Dynarec: Lightrec (x86-64 JIT). The player checks at startup that the PS4 lets it run code
# from RWX memory and switches the core to the interpreter if not (see jit_probe in main.c).
$coreDefs = @("-DPCSX", "-DHAVE_LIBRETRO", "-DNO_FRONTEND", "-DGPU_NEON",
              "-DBUILTIN_GPU=neon", "-DP_HAVE_MMAP=0", "-DP_HAVE_POSIX_MEMALIGN=1",
              "-DDISABLE_MEM_LUTS=0", "-DUSE_MINIZ", "-DNO_DYLIB", "-DNO_SOCKET",
              "-D_FILE_OFFSET_BITS=64", "-DPS4",
              "-DLIGHTREC", "-DLIGHTREC_STATIC", "-DLIGHTREC_CUSTOM_MAP=0", "-DLIGHTREC_CODE_INV=0",
              "-DLIGHTREC_ENABLE_THREADED_COMPILER=0", "-DLIGHTREC_ENABLE_DISASSEMBLER=0",
              "-DLIGHTREC_NO_DEBUG=1",
              "-DHAVE_RTHREADS",                       # threaded GPU (gpu_async.c)
              "-DHAVE_CHD", "-I$CORE\deps\libchdr\include",   # .chd disc images
              "-I$CORE\include", "-I$CORE\deps\libretro-common\include", "-I$CORE\$MINIZ",
              "-I$CORE\deps\lightning\include", "-I$CORE\deps\lightrec",
              "-I$CORE\include\lightning", "-I$CORE\include\lightrec")
$mmapOn = @("-UP_HAVE_MMAP", "-DP_HAVE_MMAP=1", "-DHAVE_MMAP=1")   # JIT code buffer needs mmap(RWX)
$async  = @("-DUSE_ASYNC_GPU")

# source -> extra flags
$coreSrc = [ordered]@{}
foreach ($f in "cdriso cdrom cdrom-async cheat database decode_xa mdec misc plugins ppf psxbios psxcommon psxcounters psxdma psxhw psxinterpreter psxmem psxevents r3000a sio spu gpu pad gte gte_nf gte_divider".Split(" ")) {
    $coreSrc["libpcsxcore\$f.c"] = @()
}
$coreSrc["libpcsxcore\new_dynarec\emu_if.c"] = @()
foreach ($f in "dma freeze registers spu nullsnd".Split(" ")) { $coreSrc["plugins\dfsound\$f.c"] = @() }
$coreSrc["plugins\dfsound\out.c"] = @("-DHAVE_LIBRETRO")
foreach ($f in "gpu vout_pl prim gpu_async".Split(" ")) { $coreSrc["plugins\gpulib\$f.c"] = $async }
# Lightrec + GNU Lightning
foreach ($f in "blockcache constprop disassembler emitter interpreter lightrec memmanager optimizer regcache".Split(" ")) {
    $coreSrc["deps\lightrec\$f.c"] = @()
}
$coreSrc["deps\lightrec\tlsf\tlsf.c"] = @()
foreach ($f in "jit_disasm jit_memory jit_names jit_note jit_print jit_size lightning".Split(" ")) {
    $coreSrc["deps\lightning\lib\$f.c"] = $mmapOn
}
$coreSrc["libpcsxcore\lightrec\plugin.c"] = $mmapOn
# libchdr (CHD images) + its LZMA / zstd decoders
$LCHDR = "deps\libchdr"
$lzmaInc = @("-I$CORE\$LCHDR\deps\lzma-26.02\include")
foreach ($f in "bitstream cdrom chd codec_cdfl codec_cdlz codec_cdzl codec_cdzs codec_flac codec_huff codec_lzma codec_zlib codec_zstd flac huffman".Split(" ")) {
    $coreSrc["$LCHDR\src\libchdr_$f.c"] = $lzmaInc
}
$coreSrc["$LCHDR\deps\lzma-26.02\src\LzmaDec.c"] = $lzmaInc
$coreSrc["$LCHDR\deps\zstd-1.5.7\zstddeclib.c"] = @()
# threads for the threaded GPU
$coreSrc["frontend\pcsxr-threads.c"] = @()
$coreSrc["deps\libretro-common\features\features_cpu.c"] = @()
$coreSrc["plugins\gpu_neon\psx_gpu_if.c"] = @("-DNEON_BUILD", "-DTEXTURE_CACHE_4BPP", "-DTEXTURE_CACHE_8BPP", "-DSIMD_BUILD")
$coreSrc["plugins\gpu_neon\psx_gpu\psx_gpu_simd.c"] = @("-DSIMD_BUILD")
$coreSrc["$MINIZ\miniz.c"] = @()
foreach ($f in "cspace main plugin".Split(" ")) { $coreSrc["frontend\$f.c"] = @() }
$coreSrc["frontend\libretro.c"] = $async

New-Item -ItemType Directory -Force build\core, build\player | Out-Null

function Compile-All($list, $root, $outdir, $flags) {
    # compiles in parallel batches; only rebuilds when the source is newer than the object
    $todo = @()
    foreach ($src in $list.Keys) {
        $obj = Join-Path $outdir (($src -replace '[\\/]', '_') -replace '\.c$', '.o')
        $full = Join-Path $root $src
        if ((Test-Path $obj) -and (Get-Item $obj).LastWriteTime -gt (Get-Item $full).LastWriteTime) { continue }
        $todo += , @($full, $obj, $list[$src])
    }
    $running = @()
    foreach ($t in $todo) {
        while (@($running | Where-Object { -not $_.HasExited }).Count -ge $Jobs) { Start-Sleep -Milliseconds 50 }
        $argv = $flags + $t[2] + @("-c", $t[0], "-o", $t[1])
        $quoted = $argv | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }
        Write-Host "CC  $(Split-Path $t[0] -Leaf)"
        $p = Start-Process clang -ArgumentList ($quoted -join ' ') -NoNewWindow -PassThru `
             -RedirectStandardError "$($t[1]).err"
        $null = $p.Handle   # PS 5.1: without touching Handle, ExitCode stays empty
        $p | Add-Member NoteProperty Obj $t[1]
        $running += $p
    }
    $running | ForEach-Object { $_.WaitForExit() }
    $failed = @($running | Where-Object { $_.ExitCode -ne 0 })
    foreach ($p in $failed) { Write-Host "FAILED: $($p.Obj)" -ForegroundColor Red; Get-Content "$($p.Obj).err" | Select-Object -First 25 }
    Get-ChildItem $outdir -Filter *.err | Where-Object { $_.Length -eq 0 } | Remove-Item
    if ($failed.Count) { throw "$($failed.Count) file(s) failed to compile" }
    return @(Get-ChildItem $outdir -Filter *.o | ForEach-Object FullName)
}

$coreObjs = @(Compile-All $coreSrc $CORE "build\core" ($base + $coreDefs))
Write-Host "Core: $($coreObjs.Count) objects" -ForegroundColor Green
if ($CoreOnly) { return }

$plSrc = [ordered]@{}
foreach ($f in Get-ChildItem src\*.c) { $plSrc[$f.Name] = @() }
$plObjs = @(Compile-All $plSrc (Resolve-Path src).Path "build\player" ($base + @("-Wall", "-I$CORE\deps\libretro-common\include", "-Isrc")))
# small fixes that need the core's own headers (e.g. cheatfix.c: code-patching cheats + JIT)
$fixSrc = [ordered]@{}
foreach ($f in Get-ChildItem corefix\*.c) { $fixSrc[$f.Name] = @() }
New-Item -ItemType Directory -Force build\corefix | Out-Null
$plObjs += @(Compile-All $fixSrc (Resolve-Path corefix).Path "build\corefix" ($base + $coreDefs + @("-I$CORE\libpcsxcore")))

$libs = @("-lc", "-lm", "-lkernel", "-lc++", "-lSceVideoOut", "-lSceUserService", "-lScePad",
          "-lSceAudioOut", "-lSceSystemService", "-lSceSysmodule", "-lpthread")
Write-Host "LD  eboot.elf"
& ld.lld -m elf_x86_64 -pie --script "$TC\link.x" --eh-frame-hdr --wrap=fstat --wrap=stat --wrap=sysconf --wrap=ApplyCheats -o build\eboot.elf "-L$TC\lib" @libs "$TC\lib\crt1.o" @plObjs @coreObjs
if ($LASTEXITCODE) { throw "link failed" }

New-Item -ItemType Directory -Force out\sce_sys\about, out\sce_module | Out-Null
& "$BIN\create-fself.exe" "-in=build\eboot.elf" "-out=build\eboot.oelf" "--eboot" "out\eboot.bin" "--paid" "0x3800000000000011"
if ($LASTEXITCODE) { throw "create-fself failed" }
$sprx = Get-ChildItem -Recurse "$TC\samples" -Filter right.sprx | Select-Object -First 1
Copy-Item $sprx.FullName out\sce_sys\about\right.sprx
foreach ($m in "libc.prx", "libSceFios2.prx") {
    $f = Get-ChildItem -Recurse "$TC\samples" -Filter $m | Select-Object -First 1
    Copy-Item $f.FullName "out\sce_module\$m"
}
# marker the ps1-to-ps4 app uses to recognise this folder as the built-in player
Set-Content -Encoding ascii out\ps1-to-ps4-player.txt "ps1-to-ps4 player: PCSX ReARMed (GPL-2.0) + PS4 frontend, built $(Get-Date -Format s)"
Write-Host "Player built: $PSScriptRoot\out" -ForegroundColor Green
