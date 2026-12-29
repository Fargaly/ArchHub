# Builds whisper.cpp (speech-pin.json's commit) without OpenMP and with gcc, whose runtime goes inside the program, so
# nothing of Microsoft's Visual C++ is needed or shipped. The same source and compiler give the same bytes anywhere:
# no link timestamps, a fixed source date and no folder names. Used by speech-parts.yml and release.yml.
param([Parameter(Mandatory = $true)][string]$Source, [Parameter(Mandatory = $true)][string]$Out)
$ErrorActionPreference = 'Stop'
$Source = (Resolve-Path -LiteralPath $Source).Path.Replace('\', '/')
$build = "$Source-build"
gcc --version; cmake --version; ninja --version
$env:SOURCE_DATE_EPOCH = '0'
$map = "-ffile-prefix-map=$Source=whisper -ffile-prefix-map=$build=build"
$link = '-static -Wl,--no-insert-timestamp'
# One program for every processor: the part that fits is chosen when it starts.
cmake -S $Source -B $build -G Ninja -DCMAKE_C_COMPILER=gcc -DCMAKE_CXX_COMPILER=g++ -DCMAKE_BUILD_TYPE=Release `
  "-DCMAKE_C_FLAGS=$map" "-DCMAKE_CXX_FLAGS=$map" `
  -DGGML_OPENMP=OFF -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=ON -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON `
  -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF -DWHISPER_SDL2=OFF -DWHISPER_CURL=OFF `
  "-DCMAKE_EXE_LINKER_FLAGS=$link" "-DCMAKE_SHARED_LINKER_FLAGS=$link -Wl,--exclude-libs,ALL" `
  "-DCMAKE_MODULE_LINKER_FLAGS=$link -Wl,--exclude-libs,ALL"
if ($LASTEXITCODE -ne 0) { throw 'Configure failed.' }
cmake --build $build
if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
Copy-Item "$build/bin/whisper-cli.exe", "$build/bin/*.dll" $Out
Copy-Item "$Source/LICENSE" "$Out/LICENSE-whisper.cpp.txt"
# gcc's runtime is inside the program (GPL with the GCC Runtime Library Exception), and so is winpthreads.
$gcc = Split-Path (Split-Path (Get-Command gcc).Source)
$texts = @(Get-ChildItem $gcc -Recurse -File -Include COPYING.RUNTIME, COPYING -ErrorAction SilentlyContinue |
  Where-Object FullName -Match 'gcc|winpthreads')
"Licence texts found with gcc: $($texts.Count)"
foreach ($text in $texts) { Copy-Item $text.FullName ("$Out/LICENSE-{0}-{1}.txt" -f $text.Directory.Name, $text.Name) -Force }
Get-ChildItem $Out -File | Sort-Object Name | ForEach-Object { "FILE $($_.Name) $((Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant())" }
