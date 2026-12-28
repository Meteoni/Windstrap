// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../process.hpp"
#include <commctrl.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <shlobj.h>
#include <microsoft.ui.xaml.window.h>
#undef GetCurrentTime
#include <winrt/Microsoft.UI.Xaml.h>
#include <winrt/Microsoft.UI.Xaml.Automation.h>
#include <winrt/Microsoft.UI.Xaml.Controls.h>
#include <winrt/Microsoft.UI.Xaml.Controls.Primitives.h>
#include <winrt/Microsoft.UI.Xaml.Input.h>
#include <winrt/Microsoft.UI.Xaml.Markup.h>
#include <winrt/Microsoft.UI.Xaml.Media.h>
#include <winrt/Microsoft.UI.Xaml.Media.Imaging.h>
#include <winrt/Microsoft.UI.Dispatching.h>
#include <winrt/Windows.ApplicationModel.DataTransfer.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Storage.h>
#include <winrt/Windows.Storage.Streams.h>
#include <winrt/Windows.System.h>
#include <winrt/Windows.UI.Text.h>
#include <algorithm>

namespace kit::ui {
using namespace winrt;
using namespace Microsoft::UI::Xaml;
using namespace Microsoft::UI::Xaml::Controls;

Windows::Foundation::IAsyncAction preview_settings(FrameworkElement owner, Json module, IconElement icon);

inline HWND hwnd(const Window& window) {
    HWND handle;
    check_hresult(window.as<IWindowNative>()->get_WindowHandle(&handle));
    return handle;
}

// Keep the window material continuous behind the native caption buttons.
inline void set_mica_content(const Window& window, const FrameworkElement& content) {
    Grid shell;
    RowDefinition header, body;
    header.Height({0, GridUnitType::Auto});
    shell.RowDefinitions().Append(header);
    shell.RowDefinitions().Append(body);
    TitleBar title_bar;
    title_bar.Title(window.Title());
    shell.Children().Append(title_bar);
    Grid::SetRow(content, 1);
    shell.Children().Append(content);
    window.SystemBackdrop(Media::MicaBackdrop());
    window.Content(shell);
    window.ExtendsContentIntoTitleBar(true);
    window.SetTitleBar(title_bar);
}

inline hstring label(const std::string& text) { return hstring(wide(text)); }
inline std::string text(const hstring& value) { return utf8(value); }

inline TextBlock heading(std::wstring_view value, double size = 20) {
    TextBlock block;
    block.Text(value);
    block.FontSize(size);
    block.FontWeight(Windows::UI::Text::FontWeights::SemiBold());
    block.TextWrapping(TextWrapping::Wrap);
    return block;
}

inline TextBlock paragraph(std::wstring_view value) {
    TextBlock block;
    block.Text(value);
    block.TextWrapping(TextWrapping::Wrap);
    return block;
}

inline Button button(std::wstring_view caption, auto handler) {
    Button control;
    control.Content(box_value(hstring(caption)));
    control.Click([handler](auto&&, auto&&) { handler(); });
    return control;
}

template <typename T = FrameworkElement>
T named(const FrameworkElement& tree, std::wstring_view name) { return tree.FindName(name).as<T>(); }

inline Style accent() {
    return Application::Current().Resources().Lookup(box_value(L"AccentButtonStyle")).as<Style>();
}

inline std::vector<fs::path> pick(HWND owner, bool folder, bool multiple, std::wstring_view filter = {}) {
    auto dialog = create_instance<IFileOpenDialog>(CLSID_FileOpenDialog);
    DWORD options;
    check_hresult(dialog->GetOptions(&options));
    check_hresult(dialog->SetOptions(options | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST |
        (folder ? FOS_PICKFOLDERS : FOS_FILEMUSTEXIST) | (multiple ? FOS_ALLOWMULTISELECT : 0)));
    if (!filter.empty()) {
        std::wstring pattern(filter);
        COMDLG_FILTERSPEC type{L"Supported files", pattern.c_str()};
        check_hresult(dialog->SetFileTypes(1, &type));
    }
    auto result = dialog->Show(owner);
    if (result == HRESULT_FROM_WIN32(ERROR_CANCELLED)) return {};
    check_hresult(result);
    com_ptr<IShellItemArray> items;
    check_hresult(dialog->GetResults(items.put()));
    DWORD count;
    check_hresult(items->GetCount(&count));
    std::vector<fs::path> paths;
    for (DWORD index = 0; index < count; ++index) {
        com_ptr<IShellItem> item;
        check_hresult(items->GetItemAt(index, item.put()));
        PWSTR path;
        check_hresult(item->GetDisplayName(SIGDN_FILESYSPATH, &path));
        paths.emplace_back(path);
        CoTaskMemFree(path);
    }
    return paths;
}

inline void set_accessible_name(const DependencyObject& control, std::wstring_view value) {
    Automation::AutomationProperties::SetName(control, value);
}

inline constexpr Thickness single_line_padding{8, 4, 8, 6};

inline FontIcon glyph(const std::string& value) {
    FontIcon icon;
    icon.FontFamily(Media::FontFamily(L"Segoe Fluent Icons"));
    icon.Glyph(label(value));
    return icon;
}

inline IconElement sidebar_icon(const std::string& code, Media::ImageSource source = nullptr) {
    constexpr double size = 16;
    if (source) {
        ImageIcon icon;
        icon.Source(source);
        icon.Width(size);
        icon.Height(size);
        return icon;
    }
    auto icon = glyph(code);
    icon.FontSize(size);
    return icon;
}

inline Windows::Foundation::IAsyncOperation<ImageIcon> load_module_icon(fs::path path) {
    auto extension = path.extension().wstring();
    if (_wcsicmp(extension.c_str(), L".svg") && _wcsicmp(extension.c_str(), L".png") && _wcsicmp(extension.c_str(), L".ico")) {
        throw hresult_invalid_argument(L"Choose a supported image file.");
    }
    auto file = co_await Windows::Storage::StorageFile::GetFileFromPathAsync(path.make_preferred().wstring());
    auto stream = co_await file.OpenReadAsync();
    ImageIcon icon;
    icon.Width(20);
    icon.Height(20);
    if (_wcsicmp(extension.c_str(), L".svg") == 0) {
        Media::Imaging::SvgImageSource svg;
        if (co_await svg.SetSourceAsync(stream) != Media::Imaging::SvgImageSourceLoadStatus::Success) {
            throw hresult_invalid_argument(L"Windows could not render this SVG icon.");
        }
        icon.Source(svg);
    } else {
        Media::Imaging::BitmapImage png;
        co_await png.SetSourceAsync(stream);
        icon.Source(png);
    }
    co_return icon;
}

// Let Windows enforce the minimum at the current monitor's DPI.
inline void minimum_size(HWND window, LPARAM param, int width, int height) {
    auto size = reinterpret_cast<MINMAXINFO*>(param);
    auto dpi = GetDpiForWindow(window);
    size->ptMinTrackSize = {MulDiv(width, dpi, 96), MulDiv(height, dpi, 96)};
}
}  // namespace kit::ui
