param(
    [string]$WindhawkRoot,
    [string]$Compiler,
    [string]$AuthoringSupport,
    [string]$Distribution,
    [ValidateSet('All','Bundler','Launcher','Runtime')][string]$Target = 'All',
    [switch]$Restore
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$build = Join-Path $root 'build'
$deps = Join-Path $build 'deps'
$nuget = Join-Path $deps 'nuget'
$windowsAppRuntimePackage = Join-Path $nuget 'microsoft.windowsappsdk.runtime.1.8.260921001'
$dist = if ($Distribution) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Distribution) } else { Join-Path $root 'dist/Windstrap' }
$dist = [IO.Path]::GetFullPath($dist)
$legacyLayout = ((Test-Path "$dist/Windstrap.pri" -PathType Leaf) -and (Test-Path "$dist/bundler.xaml" -PathType Leaf)) -or
    ((Test-Path "$dist/Bundle.exe" -PathType Leaf) -and (Test-Path "$dist/authoring/windhawk-core.dll" -PathType Leaf)) -or
    (Test-Path "$dist/templates/standard/Launcher.exe" -PathType Leaf)
if ($legacyLayout -and ((Get-Item -LiteralPath $dist -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Use a regular directory to migrate a flat Windstrap build.'
}
if ($legacyLayout -and $Target -in 'All','Bundler' -and (Test-Path -LiteralPath "$dist/app")) {
    throw 'The legacy output already contains an app entry. Use -Distribution to build into a separate folder.'
}
$app = if ($legacyLayout) { $dist } else { Join-Path $dist 'app' }
$bundlerEntry = "$build/native/BundlerEntry-standard/Windstrap.exe"
$kitItems = @('Windstrap.exe','Windstrap.pri','bundler.xaml','Bundle.exe','authoring','runtime','engine','templates','licenses')
$upstream = '7413a57a3f964a6e0e11f491f388da103d947a5d'
New-Item -ItemType Directory -Force $deps, $nuget, "$deps/include", $app | Out-Null

function Invoke-Checked([string]$program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program exited with code $LASTEXITCODE" }
}

if ($Restore) {
    if (!(Test-Path "$deps/include/json.hpp")) {
        Invoke-Checked curl.exe @('-fLsS', 'https://raw.githubusercontent.com/nlohmann/json/v3.12.0/single_include/nlohmann/json.hpp', '-o', "$deps/include/json.hpp")
    }
    if (!(Test-Path "$deps/windhawk-$upstream/LICENSE")) {
        Invoke-Checked curl.exe @('-fLsS', "https://codeload.github.com/ramensoftware/windhawk/zip/$upstream", '-o', "$deps/windhawk.zip")
        Expand-Archive -LiteralPath "$deps/windhawk.zip" -DestinationPath $deps -Force
    }
    if (!(Test-Path "$deps/libyaml-0.2.5/License")) {
        Invoke-Checked curl.exe @('-fLsS', 'https://codeload.github.com/yaml/libyaml/zip/refs/tags/0.2.5', '-o', "$deps/libyaml.zip")
        Expand-Archive -LiteralPath "$deps/libyaml.zip" -DestinationPath $deps -Force
    }
    $packages = [ordered]@{
        'microsoft.windows.cppwinrt' = '2.0.250303.1'
        'microsoft.web.webview2' = '1.0.3179.45'
        'microsoft.windowsappsdk.base' = '1.8.251216001'
        'microsoft.windowsappsdk.foundation' = '1.8.260803002'
        'microsoft.windowsappsdk.interactiveexperiences' = '1.8.260708001'
        'microsoft.windowsappsdk.winui' = '1.8.260803003'
        'microsoft.windowsappsdk.dwrite' = '1.8.25122902'
        'microsoft.windowsappsdk.widgets' = '1.8.251231004'
        'microsoft.windowsappsdk.ai' = '1.8.79'
        'microsoft.windowsappsdk.ml' = '1.8.2223'
        'microsoft.windowsappsdk.runtime' = '1.8.260921001'
    }
    foreach ($entry in $packages.GetEnumerator()) {
        $id = $entry.Key
        $version = $entry.Value
        $package = "$id.$version"
        if (!(Test-Path "$nuget/$package/.extracted")) {
            if (!(Test-Path "$nuget/$package.nupkg")) {
                Invoke-Checked curl.exe @('-fLsS', "https://api.nuget.org/v3-flatcontainer/$id/$version/$package.nupkg", '-o', "$nuget/$package.nupkg")
            }
            New-Item -ItemType Directory -Force "$nuget/$package" | Out-Null
            Invoke-Checked tar.exe @('-xf', "$nuget/$package.nupkg", '-C', "$nuget/$package")
            New-Item -ItemType File -Force "$nuget/$package/.extracted" | Out-Null
        }
    }
}
if (!(Test-Path "$deps/include/json.hpp") -or !(Test-Path "$deps/windhawk-$upstream/LICENSE")) {
    throw 'Restore the pinned dependencies first by passing -Restore.'
}

$visualStudio = & "${env:ProgramFiles(x86)}/Microsoft Visual Studio/Installer/vswhere.exe" -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$visualStudio) { throw 'Visual Studio Build Tools with the C++ x64 workload are required.' }
$msbuild = Join-Path $visualStudio 'MSBuild/Current/Bin/amd64/MSBuild.exe'

if ($Target -in 'All','Runtime') {
    # Build the pinned engine with the two changes that let it share a process with another copy.
    $engineSource = "build/deps/windhawk-$upstream"
    $patch = "$root/src/engine/windhawk-engine.patch"
    & git -C $root apply "--directory=$engineSource" --reverse --check $patch 2>$null
    if ($LASTEXITCODE -ne 0) { Invoke-Checked git @('-C', $root, 'apply', "--directory=$engineSource", $patch) }
    $engineSolution = [IO.Path]::GetFullPath("$root/$engineSource/src/windhawk") + '\'
    Invoke-Checked $msbuild @("${engineSolution}engine/engine.vcxproj", '-m', '-v:minimal', '/p:Configuration=Release', '/p:Platform=x64', "/p:SolutionDir=$engineSolution")
    if (!$WindhawkRoot -and (!$AuthoringSupport -or !$Compiler)) {
        $WindhawkRoot = @($env:WINDHAWK_SDK, "$env:ProgramFiles/Windhawk", "$env:LOCALAPPDATA/Windhawk", "$env:USERPROFILE/Portable Programs/Windhawk") |
            Where-Object { $_ -and (Test-Path "$_/Compiler/bin/clang++.exe") -and (Test-Path "$_/windhawk-core.dll") } |
            Select-Object -First 1
    }
    if (!$Compiler) {
        if (!$WindhawkRoot) { throw 'Pass -Compiler with the path to an LLVM-MinGW Clang executable.' }
        $Compiler = Join-Path $WindhawkRoot 'Compiler/bin/clang++.exe'
    }
    $clang = (Resolve-Path -LiteralPath $Compiler).Path
    $support = "$app/authoring"
    if ($AuthoringSupport) {
        $supportSource = (Resolve-Path -LiteralPath $AuthoringSupport).Path
        $parser = Join-Path $supportSource 'windhawk-core.dll'
        $headers = Join-Path $supportSource 'include'
        $symbolFiles = @("$supportSource/symbols", "$supportSource/../engine/1/64")
    } else {
        if (!$WindhawkRoot) { throw 'Pass -AuthoringSupport with the pinned parser, headers, and x64 import library, or pass -WindhawkRoot to seed these files.' }
        $parser = Join-Path $WindhawkRoot 'windhawk-core.dll'
        $headers = Join-Path $WindhawkRoot 'Compiler/include'
        $symbolFiles = @()
    }
    if ($WindhawkRoot) { $symbolFiles += Get-ChildItem "$WindhawkRoot/Engine/*/64" -Directory | ForEach-Object FullName }
    $symbolFiles = $symbolFiles | Where-Object { Test-Path "$_/msdia140_windhawk.dll" } | Select-Object -First 1
    if (!$symbolFiles) { throw 'The symbol DLLs (msdia140_windhawk.dll and symsrv_windhawk.dll) were not found. Pass -WindhawkRoot, or add a symbols folder to -AuthoringSupport.' }
    New-Item -ItemType Directory -Force "$support/include" | Out-Null
    $files = @(@{Source=$parser; Destination="$support/windhawk-core.dll"}, @{Source="${engineSolution}Release/64/windhawk.lib"; Destination="$support/windhawk.lib"})
    foreach ($header in 'windhawk_api.h','windhawk_api_internal.h','windhawk_tool_mod.h','windhawk_utils.h') {
        $files += @{Source=(Join-Path $headers $header); Destination="$support/include/$header"}
    }
    $files += @{Source="$root/src/windstrap_api.h"; Destination="$support/include/windstrap_api.h"}
    $engine = "$app/engine/1"
    New-Item -ItemType Directory -Force "$engine/64" | Out-Null
    $files += @{Source="${engineSolution}Release/64/windhawk.dll"; Destination="$engine/64/windhawk.dll"},
        @{Source="$root/src/engine/mod-imports.manifest"; Destination="$engine/64/mod-imports.manifest"},
        @{Source="$root/src/engine/engine.ini"; Destination="$engine/engine.ini"}
    foreach ($file in 'msdia140_windhawk.dll','symsrv_windhawk.dll','symsrv.yes') {
        $files += @{Source="$symbolFiles/$file"; Destination="$engine/64/$file"}
    }
    foreach ($file in $files) {
        $source = (Resolve-Path -LiteralPath $file.Source).Path
        if ($source -ne [IO.Path]::GetFullPath($file.Destination)) {
            Copy-Item -LiteralPath $source -Destination $file.Destination -Force
        }
    }
    New-Item -ItemType Directory -Force "$app/runtime" | Out-Null
    $flags = @('--driver-mode=g++','--target=x86_64-w64-windows-gnu','-fuse-ld=lld','-stdlib=libc++','-std=c++23','-O2','-static','-DUNICODE','-D_UNICODE',"-I$deps/include")
    Invoke-Checked $clang ($flags + @('-shared','-Wno-dll-attribute-on-redeclaration',"-I$support/include",
        "$root/src/runtime/compat.cpp",'-o',"$app/runtime/windhawk.dll"))
    Invoke-Checked $clang ($flags + @('-municode',"$root/src/runtime/worker.cpp",'-o',"$app/runtime/Worker.exe"))
    Invoke-Checked $clang ($flags + @('-municode','-mwindows','-s',"$root/src/runtime/start-bundle.cpp",'-lshell32','-lwevtapi','-o',"$support/StartBundle.exe"))
    Copy-Item -LiteralPath "$root/src/ui/kit.ico" -Destination "$support/default.ico" -Force
    Copy-Item -LiteralPath "$root/src/runtime/worker-imports.manifest" -Destination "$app/runtime"
    Invoke-Checked $clang ($flags + @('-municode',"$root/src/cli.cpp","$root/src/authoring.cpp",'-lbcrypt','-lole32','-o',"$app/Bundle.exe"))
}

if ($Target -ne 'Runtime') {
    $x64Runtime = "$windowsAppRuntimePackage/tools/MSIX/win10-x64/Microsoft.WindowsAppRuntime.1.8.msix"
    if (!(Test-Path $x64Runtime) -or !(Test-Path "$deps/libyaml-0.2.5/License")) { throw 'Restore Windows App SDK and LibYAML with -Restore.' }
    if ($Target -in 'All','Bundler') {
        Invoke-Checked $msbuild @("$root/src/runtime/IconConverter.vcxproj", '-m', '-v:minimal', '/p:Configuration=Release', '/p:Platform=x64')
        New-Item -ItemType Directory -Force "$app/authoring" | Out-Null
        Copy-Item -LiteralPath "$build/native/IconConverter/IconConverter.exe" -Destination "$app/authoring/IconConverter.exe" -Force
        Copy-Item -LiteralPath "$root/src/ui/fluent-icons.json" -Destination "$app/authoring/fluent-icons.json" -Force
    }
    $payload = "$deps/windows-runtime"
    if (!(Test-Path "$payload/AppxManifest.xml")) {
        New-Item -ItemType Directory -Force $payload | Out-Null
        Invoke-Checked tar.exe @('-xf', $x64Runtime, '-C', $payload)
    }
    $payload = (Resolve-Path -LiteralPath $payload).Path
    $resourceIndex = "$deps/windstrap-resources.pri"
    if (!(Test-Path $resourceIndex)) {
        $makePri = "${env:ProgramFiles(x86)}/Windows Kits/10/bin/10.0.26100.0/x64/makepri.exe"
        $indexInput = "$deps/pri-input"
        $indexConfig = "$deps/priconfig.xml"
        New-Item -ItemType Directory -Force $indexInput | Out-Null
        Get-ChildItem -LiteralPath $payload -File -Filter '*.pri' | Where-Object Name -Ne 'resources.pri' |
            Copy-Item -Destination $indexInput -Force
        Invoke-Checked $makePri @('createconfig','/cf',$indexConfig,'/dq','en-US','/o') | Out-Null
        [xml]$indexXml = Get-Content -Raw -LiteralPath $indexConfig
        $indexXml.resources.RemoveChild($indexXml.resources.packaging) | Out-Null
        $indexXml.Save($indexConfig)
        Invoke-Checked $makePri @('new','/pr',$indexInput,'/cf',$indexConfig,'/in','Windstrap','/of',$resourceIndex,'/o') | Out-Null
    }
    if (!(Test-Path "$deps/projections/winrt/Microsoft.UI.Xaml.h")) {
        $packages = Get-ChildItem $nuget -Directory
        $winmd = Get-ChildItem $packages.FullName -Recurse -Filter '*.winmd' |
            Where-Object { $_.FullName -match '\\metadata\\|\\lib\\Microsoft.Web.WebView2.Core.winmd$' } |
            Group-Object Name | ForEach-Object { $_.Group[0].FullName }
        Invoke-Checked "$nuget/microsoft.windows.cppwinrt.2.0.250303.1/bin/cppwinrt.exe" (@('-input','local') + $winmd + @('-output',"$deps/projections"))
    }

    # Convert WinAppSDK's app-local activation declarations from the pinned framework MSIX.
    [xml]$packageManifest = Get-Content -Raw -LiteralPath "$payload/AppxManifest.xml"
    $activation = [ordered]@{}
    foreach ($extension in $packageManifest.Package.Extensions.Extension) {
        foreach ($server in $extension.InProcessServer) {
            if (!$server) { continue }
            $path = [string]$server.Path
            if (!$activation.Contains($path)) { $activation[$path] = [System.Collections.Generic.List[string]]::new() }
            foreach ($class in $server.ActivatableClass) {
                $activation[$path].Add("<winrt:activatableClass name=`"$($class.ActivatableClassId)`" threadingModel=`"both`"/>")
            }
        }
        foreach ($proxy in $extension.ProxyStub) {
            if (!$proxy -or $proxy.Path -in 'PushNotificationsLongRunningTask.ProxyStub.dll','Microsoft.Windows.Widgets.dll') { continue }
            $path = [string]$proxy.Path
            if (!$activation.Contains($path)) { $activation[$path] = [System.Collections.Generic.List[string]]::new() }
            $activation[$path].Add("<asmv3:comClass clsid=`"{$($proxy.ClassId.Trim('{}'))}`"/>")
            foreach ($interface in $proxy.Interface) {
                $activation[$path].Add("<asmv3:comInterfaceProxyStub name=`"$($interface.Name)`" iid=`"{$($interface.InterfaceId.Trim('{}'))}`"/>")
            }
        }
    }
    $files = foreach ($entry in $activation.GetEnumerator()) {
        "<asmv3:file name=`"$($entry.Key)`">`n$($entry.Value -join "`n")`n</asmv3:file>"
    }
    @"
<?xml version="1.0" encoding="utf-8"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" xmlns:asmv3="urn:schemas-microsoft-com:asm.v3" xmlns:winrt="urn:schemas-microsoft-com:winrt.v1" manifestVersion="1.0">
$($files -join "`n")
</assembly>
"@ | Set-Content -Encoding utf8 -LiteralPath "$deps/runtime.manifest"

    foreach ($privilege in 'standard','administrator') {
        $level = if ($privilege -eq 'administrator') { 'requireAdministrator' } else { 'asInvoker' }
        @"
<?xml version="1.0" encoding="utf-8"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="Windstrap" version="1.0.0.0" processorArchitecture="amd64"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="$level" uiAccess="false"/></requestedPrivileges></security></trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings><dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2</dpiAwareness></windowsSettings></application>
</assembly>
"@ | Set-Content -Encoding utf8 -LiteralPath "$deps/$privilege.manifest"
    }

    $variants = @()
    if ($Target -in 'All','Bundler') {
        Invoke-Checked $msbuild @("$root/src/ui/Kit.vcxproj", '-m', '-v:minimal', '/p:Configuration=Release', '/p:Platform=x64',
            '/p:KitApp=BundlerEntry', '/p:Privilege=standard')
        $variants += @{App='Bundler'; Privilege='standard'; Destination=$app; Binary='Windstrap.exe'; Xaml='bundler.xaml'}
    }
    if ($Target -in 'All','Launcher') {
        foreach ($mode in 'standard','administrator') {
            $variants += @{App='Launcher'; Privilege=$mode; Destination="$app/templates/$mode"; Binary='Launcher.exe'; Xaml='settings.xaml'}
        }
    }
    $runtimeItems = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($variant in $variants) {
        Invoke-Checked $msbuild @("$root/src/ui/Kit.vcxproj", '-m', '-v:minimal', '/p:Configuration=Release', '/p:Platform=x64',
            "/p:KitApp=$($variant.App)", "/p:Privilege=$($variant.Privilege)")
        $destination = $variant.Destination
        New-Item -ItemType Directory -Force $destination | Out-Null
        foreach ($file in Get-ChildItem $payload -File -Recurse) {
            if ($file.FullName -eq "$payload\resources.pri" -or
                ($file.Extension -notin '.dll','.mui','.png','.winmd','.xaml','.xbf','.pri' -and $file.Name -notlike 'workloads*.json' -and $file.Name -notin 'RestartAgent.exe','Map.html')) { continue }
            $relative = $file.FullName.Substring($payload.Length + 1)
            if ($legacyLayout -and $variant.App -eq 'Bundler') { [void]$runtimeItems.Add(($relative -split '\\', 2)[0]) }
            $copy = Join-Path $destination $relative
            $existing = Get-Item -LiteralPath $copy -ErrorAction SilentlyContinue
            if ($existing -and $existing.Length -eq $file.Length -and $existing.LastWriteTimeUtc -eq $file.LastWriteTimeUtc) { continue }
            New-Item -ItemType Directory -Force (Split-Path -Parent $copy) | Out-Null
            Copy-Item -LiteralPath $file.FullName -Destination $copy -Force
        }
        $crt = Get-ChildItem "$visualStudio/VC/Redist/MSVC/*/x64/Microsoft.VC143.CRT" -Directory | Sort-Object FullName | Select-Object -Last 1
        if ($crt) {
            foreach ($file in Get-ChildItem -LiteralPath $crt.FullName -File -Filter '*.dll') {
                Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
                if ($legacyLayout -and $variant.App -eq 'Bundler') { [void]$runtimeItems.Add($file.Name) }
            }
        }
        Copy-Item -LiteralPath "$build/native/$($variant.App)-$($variant.Privilege)/$($variant.Binary)" -Destination $destination -Force
        Copy-Item -LiteralPath $resourceIndex -Destination (Join-Path $destination ([IO.Path]::ChangeExtension($variant.Binary, '.pri'))) -Force
        Copy-Item -LiteralPath "$root/src/ui/$($variant.Xaml)" -Destination $destination -Force
    }
}

$licenses = "$app/licenses"
New-Item -ItemType Directory -Force $licenses | Out-Null
Copy-Item -LiteralPath "$root/LICENSE" -Destination "$licenses/GPL-3.0.txt" -Force
Copy-Item -LiteralPath "$root/THIRD-PARTY.md", "$root/licenses/nlohmann-json-MIT.txt" -Destination $licenses -Force
if (Test-Path "$deps/libyaml-0.2.5/License") {
    Copy-Item -LiteralPath "$deps/libyaml-0.2.5/License" -Destination "$licenses/LibYAML.txt" -Force
}
if (Test-Path -LiteralPath $windowsAppRuntimePackage -PathType Container) {
    Copy-Item -LiteralPath "$windowsAppRuntimePackage/license.txt" -Destination "$licenses/WindowsAppSDK-License.txt" -Force
    Copy-Item -LiteralPath "$windowsAppRuntimePackage/NOTICE.txt" -Destination "$licenses/WindowsAppSDK-Notice.txt" -Force
}
if ($Target -in 'All','Runtime') {
    $compilerRoot = Split-Path -Parent (Split-Path -Parent $clang)
    if (Test-Path -LiteralPath "$compilerRoot/LICENSE.TXT" -PathType Leaf) {
        Copy-Item -LiteralPath "$compilerRoot/LICENSE.TXT" -Destination "$licenses/LLVM-MinGW.txt" -Force
    }
    $mingwNotices = "$compilerRoot/x86_64-w64-mingw32/share/mingw32"
    if (Test-Path -LiteralPath $mingwNotices -PathType Container) {
        Get-ChildItem -LiteralPath $mingwNotices -File -Filter 'COPYING*' | Copy-Item -Destination $licenses -Force
    }
}

if ($Target -in 'All','Bundler') {
    $launcher = Join-Path $dist 'Windstrap.exe'
    if (!$legacyLayout) {
        Copy-Item -LiteralPath $bundlerEntry -Destination $launcher -Force
    } else {
        # Move generated entries after a successful build and leave unrelated root files in place.
        $folder = Get-Item -LiteralPath $dist -Force
        $items = @(Get-ChildItem -LiteralPath $folder.FullName -Force | Where-Object { $_.Name -in $kitItems -or $runtimeItems.Contains($_.Name) })
        $id = [Guid]::NewGuid().ToString('N')
        $stagingApp = Join-Path $folder.FullName ".windstrap-app-$id"
        $stagingEntry = Join-Path $folder.FullName ".windstrap-entry-$id.exe"
        $destination = Join-Path $folder.FullName 'app'
        $moved = [System.Collections.Generic.List[System.IO.FileSystemInfo]]::new()
        $published = $false
        try {
            [IO.Directory]::CreateDirectory($stagingApp) | Out-Null
            Copy-Item -LiteralPath $bundlerEntry -Destination $stagingEntry
            foreach ($item in $items) {
                Move-Item -LiteralPath $item.FullName -Destination (Join-Path $stagingApp $item.Name)
                $moved.Add($item)
            }
            [IO.Directory]::Move($stagingApp, $destination)
            $published = $true
            [IO.File]::Move($stagingEntry, $launcher)
        } catch {
            if ($published) { [IO.Directory]::Move($destination, $stagingApp) }
            foreach ($item in $moved) {
                Move-Item -LiteralPath (Join-Path $stagingApp $item.Name) -Destination $item.FullName
            }
            if ([IO.File]::Exists($stagingEntry)) { [IO.File]::Delete($stagingEntry) }
            if ([IO.Directory]::Exists($stagingApp)) { [IO.Directory]::Delete($stagingApp) }
            throw
        }
    }
}
