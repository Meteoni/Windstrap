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
$kitItems = @('Windstrap.exe','Windstrap.pri','bundler.xaml','Bundle.exe','ui','authoring','runtime','engine','templates','licenses')
$upstream = '1b0004cf9099d13b8020672d6130d4809e914a84'
$packages = [ordered]@{
    'microsoft.windows.cppwinrt' = @('2.0.250303.1', '955E3051B35DB1C00177ED14AB6B7B995C3B32A53FDB6C184EA53B1DBA66E439')
    'microsoft.web.webview2' = @('1.0.3179.45', '70BD381C5D67F97A6A80294001CDE125AB5B24B6D36098AD901D8E15EFD752D0')
    'microsoft.windowsappsdk.base' = @('1.8.251216001', '58F0C69AD99293E7EFD36B7F8C6EAD0E20940A5E91866B16901B9610B08642C9')
    'microsoft.windowsappsdk.foundation' = @('1.8.260803002', 'B9232041AFD605B606C6F78F442D92EAD0076453F1F2A3260D2B7F8089BCAB0E')
    'microsoft.windowsappsdk.interactiveexperiences' = @('1.8.260708001', '496EEA92D353B5D3601B67353F06DCADD6D2D9B635575ACEBE6E42587DBFAD76')
    'microsoft.windowsappsdk.winui' = @('1.8.260803003', 'BDF72C0CBC385BA6E6AB916B17D3AA00950811C9D6372D11AC2F32F1C83F2496')
    'microsoft.windowsappsdk.dwrite' = @('1.8.25122902', '77E0C020966A76C4755485A1011E48C6B888066B49CD6CBCD2A546817D803B6C')
    'microsoft.windowsappsdk.widgets' = @('1.8.251231004', '067CFFE62ED912B855AA89162062E6DB6AF6C775B8058ECB2CFBD45422E71B83')
    'microsoft.windowsappsdk.ai' = @('1.8.79', '3A32A513EE0821C39394F4C65F8699E1827A81886F79590007AF7E569F3AAFF4')
    'microsoft.windowsappsdk.ml' = @('1.8.2223', 'DC9066A72A7A728E8BABFAE3B97F9F883B7FC09FF24FD82192F23FCCB28B4A73')
    'microsoft.windowsappsdk.runtime' = @('1.8.260921001', '7C354110E299C4854713F75C6D47B594DE8C1989E5914DC72B43037EF2C6CF14')
}
$windowsAppRuntimePackage = "$nuget/microsoft.windowsappsdk.runtime.$($packages['microsoft.windowsappsdk.runtime'][0])"
$packageFolders = $packages.GetEnumerator() | ForEach-Object { "$($_.Key).$($_.Value[0])" }
New-Item -ItemType Directory -Force $deps, $nuget, "$deps/include", $app | Out-Null

function Invoke-Checked([string]$program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "$program exited with code $LASTEXITCODE" }
}

# Download a pinned file, and keep it only if it is the one this script was written for.
function Get-Pinned([string]$url, [string]$destination, [string]$hash) {
    if ((Test-Path -LiteralPath $destination) -and (Get-FileHash -LiteralPath $destination).Hash -eq $hash) { return }
    # An interrupted download only leaves the .part file, which the next one replaces.
    Invoke-Checked curl.exe @('-fLsS', $url, '-o', "$destination.part")
    $actual = (Get-FileHash -LiteralPath "$destination.part").Hash
    if ($actual -ne $hash) {
        Move-Item -LiteralPath "$destination.part" "$destination.rejected" -Force
        throw "$url has an unexpected SHA-256 hash: $actual. It was kept as $destination.rejected."
    }
    Move-Item -LiteralPath "$destination.part" $destination -Force
}

if ($Restore) {
    if (!(Test-Path "$deps/include/json.hpp")) {
        Get-Pinned 'https://raw.githubusercontent.com/nlohmann/json/v3.12.0/single_include/nlohmann/json.hpp' "$deps/include/json.hpp" AAF127C04CB31C406E5B04A63F1AE89369FCCDE6D8FA7CDDA1ED4F32DFC5DE63
    }
    if (!(Test-Path "$deps/windhawk-$upstream/LICENSE")) {
        Get-Pinned "https://codeload.github.com/ramensoftware/windhawk/zip/$upstream" "$deps/windhawk-$upstream.zip" AFB22D0B54DF3418D9E9A2CDF674834BC6743D8826AC9EB0C5F8BAD4C23D4ADC
        Expand-Archive -LiteralPath "$deps/windhawk-$upstream.zip" -DestinationPath $deps -Force
    }
    if (!(Test-Path "$deps/libyaml-0.2.5/License")) {
        Get-Pinned 'https://codeload.github.com/yaml/libyaml/zip/refs/tags/0.2.5' "$deps/libyaml.zip" 14605BAA6DFC0C4D3AB943A46A627413C0388736E453B67FE4E90C9683C8CBC8
        Expand-Archive -LiteralPath "$deps/libyaml.zip" -DestinationPath $deps -Force
    }
    foreach ($entry in $packages.GetEnumerator()) {
        $id = $entry.Key
        $version, $hash = $entry.Value
        $package = "$id.$version"
        if (!(Test-Path "$nuget/$package/.extracted")) {
            Get-Pinned "https://api.nuget.org/v3-flatcontainer/$id/$version/$package.nupkg" "$nuget/$package.nupkg" $hash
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
    $ErrorActionPreference = 'Continue' # Windows PowerShell would stop at what git says here.
    & git -C $root apply "--directory=$engineSource" --reverse --check $patch 2>$null
    $ErrorActionPreference = 'Stop'
    if ($LASTEXITCODE -ne 0) { Invoke-Checked git @('-C', $root, 'apply', "--directory=$engineSource", $patch) }
    $engineSolution = [IO.Path]::GetFullPath("$root/$engineSource/src/windhawk") + '\'
    $architectures = [ordered]@{'64'='x64'; '32'='Win32'; 'arm64'='ARM64'} # Windhawk's folder names and MSBuild's platforms.
    foreach ($platform in $architectures.Values) {
        Invoke-Checked $msbuild @("${engineSolution}windhawk.sln", '-t:engine', '-m', '-v:minimal', '/p:Configuration=Release', "/p:Platform=$platform")
    }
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
        $symbolFiles = @("$supportSource/symbols", "$supportSource/../engine/1")
    } else {
        if (!$WindhawkRoot) { throw 'Pass -AuthoringSupport with the pinned parser, headers, and x64 import library, or pass -WindhawkRoot to seed these files.' }
        $parser = Join-Path $WindhawkRoot 'windhawk-core.dll'
        $headers = Join-Path $WindhawkRoot 'Compiler/include'
        $symbolFiles = @()
    }
    # The parser comes with the headers of the same version.
    $tag = [regex]::Match((Get-Content -Raw "$root/src/authoring.hpp"), 'upstream_tag = "([^"]+)"').Groups[1].Value
    $version = (Get-Item -LiteralPath $parser).VersionInfo.ProductVersion
    if ($version -ne $tag) { throw "Windstrap needs the files of Windhawk $tag, but $parser is from $version." }
    if ($WindhawkRoot) { $symbolFiles += Get-ChildItem "$WindhawkRoot/Engine/*" -Directory | ForEach-Object FullName }
    $symbolFiles = $symbolFiles | Where-Object { $folder = $_; !($architectures.Keys | Where-Object { !(Test-Path "$folder/$_/msdia140_windhawk.dll") }) } | Select-Object -First 1
    if (!$symbolFiles) { throw 'The symbol DLLs (msdia140_windhawk.dll and symsrv_windhawk.dll) for x64, x86, and ARM64 were not found. Pass -WindhawkRoot, or add a symbols folder to -AuthoringSupport.' }
    New-Item -ItemType Directory -Force "$support/include" | Out-Null
    $files = @(@{Source=$parser; Destination="$support/windhawk-core.dll"})
    foreach ($header in 'windhawk_api.h','windhawk_api_internal.h','windhawk_tool_mod.h','windhawk_utils.h') {
        $files += @{Source=(Join-Path $headers $header); Destination="$support/include/$header"}
    }
    $files += @{Source="$root/src/windstrap_api.h"; Destination="$support/include/windstrap_api.h"}
    $engine = "$app/engine/1"
    $files += @{Source="$root/src/engine/engine.ini"; Destination="$engine/engine.ini"}
    foreach ($folder in $architectures.Keys) {
        $libraries = if ($folder -eq '64') { $support } else { "$support/$folder" }
        New-Item -ItemType Directory -Force "$engine/$folder", $libraries | Out-Null
        $files += @{Source="${engineSolution}Release/$folder/windhawk.lib"; Destination="$libraries/windhawk.lib"},
            @{Source="${engineSolution}Release/$folder/windhawk.dll"; Destination="$engine/$folder/windhawk.dll"}
        foreach ($file in 'msdia140_windhawk.dll','symsrv_windhawk.dll','symsrv.yes') {
            $files += @{Source="$symbolFiles/$folder/$file"; Destination="$engine/$folder/$file"}
        }
        $processor = @{'64'='amd64'; '32'='x86'; 'arm64'='arm64'}[$folder]
        (Get-Content -Raw "$root/src/engine/mod-imports.manifest").Replace('"amd64"', "`"$processor`"") |
            Set-Content -NoNewline -Encoding utf8 -LiteralPath "$engine/$folder/mod-imports.manifest"
    }
    foreach ($file in $files) {
        $source = (Resolve-Path -LiteralPath $file.Source).Path
        if ($source -ne [IO.Path]::GetFullPath($file.Destination)) {
            Copy-Item -LiteralPath $source -Destination $file.Destination -Force
        }
    }
    New-Item -ItemType Directory -Force "$app/runtime" | Out-Null
    $flags = @('--driver-mode=g++','--target=x86_64-w64-windows-gnu','-fuse-ld=lld','-stdlib=libc++','-std=c++23','-O2','-static','-DUNICODE','-D_UNICODE','-D_WIN32_WINNT=0x0A00','-DNTDDI_VERSION=0x0A000008',"-I$deps/include")
    # Left by builds from before tool mods ran in the engine.
    Remove-Item -LiteralPath "$app/runtime/Worker.exe", "$app/runtime/windhawk.dll", "$app/runtime/worker-imports.manifest" -ErrorAction Ignore
    New-Item -ItemType Directory -Force "$build/native/ModHost" | Out-Null
    Invoke-Checked $clang ($flags + @('-shared','-s',"$root/src/runtime/mod-host-library.cpp",'-lshell32','-luser32',
        "-Wl,--out-implib,$build/native/ModHost/ModHost.lib",'-o',"$app/runtime/ModHost.dll"))
    Invoke-Checked $clang ($flags + @('-municode','-mwindows','-s',"$root/src/runtime/mod-host.cpp","$build/native/ModHost/ModHost.lib",'-o',"$app/runtime/ModHost.exe"))
    Copy-Item -LiteralPath "$root/src/runtime/mod-host.manifest" -Destination "$app/runtime/ModHost.exe.manifest" -Force
    Invoke-Checked $clang ($flags + @('-municode','-mwindows','-s',"$root/src/runtime/start-bundle.cpp",'-lshell32','-o',"$support/StartBundle.exe"))
    Copy-Item -LiteralPath "$root/src/ui/kit.ico" -Destination "$support/default.ico" -Force

    Invoke-Checked $clang ($flags + @('-municode',"$root/src/cli.cpp","$root/src/authoring.cpp",'-lbcrypt','-lole32','-o',"$app/Bundle.exe"))
    Invoke-Checked $clang ($flags + @('-municode',"$root/tests/fixtures/protection.cpp",'-o',"$build/native/Protection.exe")) # Only for verify-bundle.py
    Invoke-Checked $clang ($flags + @('-municode',"$root/tests/fixtures/saving.cpp",'-o',"$build/native/Saving.exe")) # Only for verify-bundle.py
}

if ($Target -ne 'Runtime') {
    $x64Runtime = "$windowsAppRuntimePackage/tools/MSIX/win10-x64/Microsoft.WindowsAppRuntime.1.8.msix"
    if (($packageFolders | Where-Object { !(Test-Path "$nuget/$_/.extracted") }) -or !(Test-Path "$deps/libyaml-0.2.5/License")) {
        throw 'Restore Windows App SDK and LibYAML with -Restore.'
    }
    foreach ($used in [regex]::Matches((Get-Content -Raw "$root/src/ui/Kit.vcxproj"), 'nuget\\([^\\]+)')) {
        if ($used.Groups[1].Value -notin $packageFolders) { throw "src/ui/Kit.vcxproj uses $($used.Groups[1].Value), which isn't a package of this script." }
    }
    # Without these, apps wouldn't start on a PC that doesn't have them.
    $crt = Get-ChildItem "$visualStudio/VC/Redist/MSVC/*/x64/Microsoft.VC143.CRT" -Directory | Sort-Object FullName | Select-Object -Last 1
    if (!$crt) { throw 'The redistributable files of the Visual C++ runtime (Microsoft.VC143.CRT) were not found. Repair Visual Studio Build Tools.' }
    if ($Target -in 'All','Bundler') {
        Invoke-Checked $msbuild @("$root/src/runtime/IconConverter.vcxproj", '-m', '-v:minimal', '/p:Configuration=Release', '/p:Platform=x64')
        New-Item -ItemType Directory -Force "$app/authoring" | Out-Null
        Copy-Item -LiteralPath "$build/native/IconConverter/IconConverter.exe" -Destination "$app/authoring/IconConverter.exe" -Force
        Copy-Item -LiteralPath "$root/src/ui/fluent-icons.json" -Destination "$app/authoring/fluent-icons.json" -Force
    }
    $payload = "$deps/windows-runtime"
    $resourceIndex = "$deps/windstrap-resources.pri"
    # What is made from the packages is kept until one of them has another version. The list is written once everything is there.
    $madeFrom = "$deps/made-from.txt"
    if (!(Test-Path $madeFrom) -or (Compare-Object (Get-Content $madeFrom) $packageFolders)) {
        foreach ($made in $madeFrom, $payload, $resourceIndex, "$deps/pri-input", "$deps/projections") {
            if (Test-Path $made) { Remove-Item -LiteralPath $made -Recurse -Force }
        }
    }
    if (!(Test-Path "$payload/AppxManifest.xml")) {
        New-Item -ItemType Directory -Force $payload | Out-Null
        Invoke-Checked tar.exe @('-xf', $x64Runtime, '-C', $payload)
    }
    $payload = (Resolve-Path -LiteralPath $payload).Path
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
        $winmd = Get-ChildItem ($packageFolders | ForEach-Object { "$nuget/$_" }) -Recurse -Filter '*.winmd' |
            Where-Object { $_.FullName -match '\\metadata\\|\\lib\\Microsoft.Web.WebView2.Core.winmd$' } |
            Group-Object Name | ForEach-Object { $_.Group[0].FullName }
        Invoke-Checked "$nuget/microsoft.windows.cppwinrt.$($packages['microsoft.windows.cppwinrt'][0])/bin/cppwinrt.exe" (@('-input','local') + $winmd + @('-output',"$deps/projections"))
    }
    $packageFolders | Set-Content -LiteralPath $madeFrom

    # The parts of the Windows App SDK that nothing here uses: AI, which is a third of its size, widgets, push notifications,
    # installing the SDK itself, and the metadata that only compilers read.
    $unused = '^(onnxruntime|DirectML|workloads|NPUDetect|Microsoft\.Windows\.(AI|Workloads|Private\.Workloads|SemanticSearch|Widgets))\b|^onnxruntime_|' +
        '^PushNotificationsLongRunningTask\b|DeploymentExtensions\.|\.winmd$'

    # Convert WinAppSDK's app-local activation declarations from the pinned framework MSIX.
    [xml]$packageManifest = Get-Content -Raw -LiteralPath "$payload/AppxManifest.xml"
    $activation = [ordered]@{}
    foreach ($extension in $packageManifest.Package.Extensions.Extension) {
        foreach ($server in $extension.InProcessServer) {
            if (!$server -or $server.Path -match $unused) { continue }
            $path = [string]$server.Path
            if (!$activation.Contains($path)) { $activation[$path] = [System.Collections.Generic.List[string]]::new() }
            foreach ($class in $server.ActivatableClass) {
                $activation[$path].Add("<winrt:activatableClass name=`"$($class.ActivatableClassId)`" threadingModel=`"both`"/>")
            }
        }
        foreach ($proxy in $extension.ProxyStub) {
            if (!$proxy -or $proxy.Path -match $unused) { continue }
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
        $variants += @{App='Bundler'; Privilege='standard'; Destination="$app/ui"; Binary='Windstrap.exe'; Xaml='bundler.xaml'}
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
        # Left by builds from before these files were excluded.
        Get-ChildItem -LiteralPath $destination -File | Where-Object Name -Match $unused | Remove-Item
        Remove-Item -LiteralPath "$destination/NpuDetect" -Recurse -ErrorAction Ignore
        foreach ($file in Get-ChildItem $payload -File -Recurse) {
            if ($file.FullName -eq "$payload\resources.pri" -or $file.Name -match $unused -or
                ($file.Extension -notin '.dll','.mui','.png','.xaml','.xbf','.pri' -and $file.Name -notin 'RestartAgent.exe','Map.html')) { continue }
            $relative = $file.FullName.Substring($payload.Length + 1)
            if ($legacyLayout -and $variant.App -eq 'Bundler') { [void]$runtimeItems.Add(($relative -split '\\', 2)[0]) }
            $copy = Join-Path $destination $relative
            $existing = Get-Item -LiteralPath $copy -ErrorAction SilentlyContinue
            if ($existing -and $existing.Length -eq $file.Length -and $existing.LastWriteTimeUtc -eq $file.LastWriteTimeUtc) { continue }
            New-Item -ItemType Directory -Force (Split-Path -Parent $copy) | Out-Null
            Copy-Item -LiteralPath $file.FullName -Destination $copy -Force
        }
        foreach ($file in Get-ChildItem -LiteralPath $crt.FullName -File -Filter '*.dll') {
            Copy-Item -LiteralPath $file.FullName -Destination $destination -Force
            if ($legacyLayout -and $variant.App -eq 'Bundler') { [void]$runtimeItems.Add($file.Name) }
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
    # Left by builds from before the Bundler and its libraries had their own folder.
    $old = @(Get-ChildItem $payload -File -Recurse | ForEach-Object { $_.FullName.Substring($payload.Length + 1) }) +
        @($crt | Get-ChildItem -File -Filter '*.dll' | ForEach-Object Name) + 'Windstrap.exe','Windstrap.pri','bundler.xaml'
    foreach ($file in $old) { Remove-Item -LiteralPath "$dist/app/$file" -ErrorAction Ignore }
    foreach ($folder in $old | Where-Object { $_ -match '\\' } | ForEach-Object { "$dist/app/$(($_ -split '\\')[0])" } | Sort-Object -Unique) {
        if ((Test-Path -LiteralPath $folder) -and !(Get-ChildItem -LiteralPath $folder -File -Recurse -Force)) { Remove-Item -LiteralPath $folder -Recurse }
    }
}
