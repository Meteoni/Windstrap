// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../process.hpp"
#include <commctrl.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <shlobj.h>
#include <shcore.h>
#include <microsoft.ui.xaml.window.h>
#undef GetCurrentTime
#include <winrt/Microsoft.UI.Xaml.h>
#include <winrt/Microsoft.UI.Xaml.Automation.h>
#include <winrt/Microsoft.UI.Xaml.Controls.h>
#include <winrt/Microsoft.UI.Xaml.Controls.Primitives.h>
#include <winrt/Microsoft.UI.Xaml.Documents.h>
#include <winrt/Microsoft.UI.Xaml.Input.h>
#include <winrt/Microsoft.UI.Xaml.Markup.h>
#include <winrt/Microsoft.UI.Xaml.Media.h>
#include <winrt/Microsoft.UI.Xaml.Media.Imaging.h>
#include <winrt/Microsoft.UI.Dispatching.h>
#include <winrt/Microsoft.UI.Windowing.h>
#include <winrt/Windows.ApplicationModel.DataTransfer.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Storage.h>
#include <winrt/Windows.Storage.Streams.h>
#include <winrt/Windows.System.h>
#include <winrt/Windows.UI.Text.h>
#include <algorithm>
#include <cmath>
#include <memory>

namespace kit::ui {
using namespace winrt;
using namespace Microsoft::UI::Xaml;
using namespace Microsoft::UI::Xaml::Controls;

// Fill a panel with a module's settings page. Keep the result for as long as the controls are on screen.
std::shared_ptr<void> preview_settings(StackPanel target, Json module);

inline HWND hwnd(const Window& window) {
    HWND handle;
    check_hresult(window.as<IWindowNative>()->get_WindowHandle(&handle));
    return handle;
}

inline Media::ImageSource app_icon(int size);

// Keep the window material continuous behind the native caption buttons.
inline void set_mica_content(const Window& window, const FrameworkElement& content, const UIElement& title_content = nullptr) {
    Grid shell;
    RowDefinition header, body;
    header.Height({0, GridUnitType::Auto});
    shell.RowDefinitions().Append(header);
    shell.RowDefinitions().Append(body);
    TitleBar title_bar;
    title_bar.Title(window.Title());
    const auto handle = hwnd(window);
    const auto dpi = GetDpiForWindow(handle);
    ImageIconSource icon;
    icon.ImageSource(app_icon(MulDiv(16, dpi, 96)));
    title_bar.IconSource(icon);
    // The taskbar and Alt+Tab show the window's own icon.
    for (auto [type, metric] : {std::pair(ICON_SMALL, SM_CXSMICON), std::pair(ICON_BIG, SM_CXICON)}) {
        const int size = GetSystemMetricsForDpi(metric, dpi);
        SendMessageW(handle, WM_SETICON, type, reinterpret_cast<LPARAM>(LoadImageW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(101), IMAGE_ICON, size, size, 0)));
    }
    shell.Children().Append(title_bar);
    Grid::SetRow(content, 1);
    shell.Children().Append(content);
    window.SystemBackdrop(Media::MicaBackdrop());
    window.Content(shell);
    window.ExtendsContentIntoTitleBar(true);
    window.SetTitleBar(title_bar);
    if (title_content) {
        title_bar.Content(title_content);
        // The title bar centers its content beside the title. Center it in the window instead where there's room.
        title_bar.LayoutUpdated([handle, app_window = window.AppWindow(), weak_bar = weak_ref(title_bar), weak_content = weak_ref(title_content.as<FrameworkElement>())](auto&&, auto&&) {
            auto bar = weak_bar.get();
            auto content = weak_content.get();
            if (!bar || !content || !content.ActualWidth()) return;
            const auto margin = content.Margin();
            double left = 0;
            try { left = content.TransformToVisual(bar).TransformPoint({0, 0}).X; }
            catch (const hresult_error&) { return; } // The window is closing, and its parts are no longer connected.
            const double shift = (bar.ActualWidth() - content.ActualWidth()) / 2 - left;
            const auto parent = Media::VisualTreeHelper::GetParent(content);
            if (!parent) return; // The window is closing.
            auto space = Media::VisualTreeHelper::GetParent(parent).try_as<FrameworkElement>();
            if (!space) return;
            // WinUI reserves room for the caption buttons in pixels as if they were scaled units, too much on a scaled display.
            if (auto layout = space.Parent().try_as<Grid>(); layout && layout.ColumnDefinitions().Size()) {
                const auto buttons = layout.ColumnDefinitions().GetAt(layout.ColumnDefinitions().Size() - 1);
                const double width = app_window.TitleBar().RightInset() * 96.0 / GetDpiForWindow(handle);
                if (std::abs(buttons.Width().Value - width) > 0.5) buttons.Width({width, GridUnitType::Pixel});
            }
            // Without room for the title, the title bar aligns its content to the left.
            const double moves = parent.as<FrameworkElement>().HorizontalAlignment() == HorizontalAlignment::Left ? 1 : 2;
            const double wanted = std::clamp(margin.Left + moves * shift, 0.0, (std::max)(0.0, space.ActualWidth() - content.ActualWidth()));
            if (std::abs(shift) > 1 && std::abs(wanted - margin.Left) > 1) content.Margin({wanted, 0, 0, 0});
        });
        window.AppWindow().TitleBar().PreferredHeightOption(Microsoft::UI::Windowing::TitleBarHeightOption::Tall);
    }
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

inline Media::Brush theme_brush(std::wstring_view name) {
    return Application::Current().Resources().Lookup(box_value(hstring(name))).as<Media::Brush>();
}

inline TextBlock secondary(std::wstring_view text) {
    auto block = paragraph(text);
    block.FontSize(13);
    block.Foreground(theme_brush(L"TextFillColorSecondaryBrush"));
    return block;
}

inline Border card(UIElement const& contents, Thickness padding = {0, 1, 0, 1}) {
    Border border;
    border.Background(theme_brush(L"CardBackgroundFillColorDefaultBrush"));
    border.BorderBrush(theme_brush(L"CardStrokeColorDefaultBrush"));
    border.BorderThickness({1, 1, 1, 1});
    border.CornerRadius({7, 7, 7, 7});
    border.Padding(padding);
    border.Child(contents);
    return border;
}

// A titled option with its control on the right, its editor below, or both.
inline Border setting_card(std::wstring_view title, std::wstring_view detail, FrameworkElement const& control, FrameworkElement const& below = nullptr) {
    Grid row;
    ColumnDefinition text_column, control_column;
    control_column.Width({1, GridUnitType::Auto});
    row.ColumnDefinitions().Append(text_column);
    row.ColumnDefinitions().Append(control_column);
    row.ColumnSpacing(16);
    StackPanel texts;
    texts.Spacing(2);
    texts.VerticalAlignment(VerticalAlignment::Center);
    auto name = paragraph(title);
    name.FontSize(15);
    texts.Children().Append(name);
    if (!detail.empty()) texts.Children().Append(secondary(detail));
    row.Children().Append(texts);
    if (control) {
        control.VerticalAlignment(VerticalAlignment::Center);
        Grid::SetColumn(control, 1);
        row.Children().Append(control);
    }
    StackPanel contents;
    contents.Spacing(8);
    contents.Children().Append(row);
    if (below) contents.Children().Append(below);
    return card(contents, {14, 10, 14, 10});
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

// Ask a question. Escape, and another dialog that is already open, count as no.
inline Windows::Foundation::IAsyncOperation<bool> confirm(XamlRoot root, hstring title, hstring detail, hstring yes, hstring no,
    ContentDialogButton preferred = ContentDialogButton::Close) {
    ContentDialog dialog;
    dialog.XamlRoot(root);
    dialog.Title(box_value(title));
    if (!detail.empty()) dialog.Content(paragraph(detail));
    dialog.PrimaryButtonText(yes);
    dialog.CloseButtonText(no);
    dialog.DefaultButton(preferred);
    try { co_return co_await dialog.ShowAsync() == ContentDialogResult::Primary; }
    catch (const hresult_error&) { co_return false; }
}

// The picture on the desktop, and the copy that Windows shows in case the original is gone or has an unusual format.
// Empty while the desktop is a plain color.
inline std::vector<fs::path> desktop_wallpaper() {
    wchar_t path[MAX_PATH]{};
    SystemParametersInfoW(SPI_GETDESKWALLPAPER, ARRAYSIZE(path), path, 0);
    std::vector<fs::path> result;
    if (*path) result.push_back(path);
    // Screens that have different pictures.
    else if (auto desktop = try_create_instance<IDesktopWallpaper>(__uuidof(DesktopWallpaper), CLSCTX_ALL)) {
        UINT screens = 0;
        desktop->GetMonitorDevicePathCount(&screens);
        for (UINT index = 0; index < screens; ++index) {
            PWSTR screen = nullptr, picture = nullptr;
            if (SUCCEEDED(desktop->GetMonitorDevicePathAt(index, &screen)) && SUCCEEDED(desktop->GetWallpaper(screen, &picture)) && *picture) result.push_back(picture);
            CoTaskMemFree(screen);
            CoTaskMemFree(picture);
        }
    }
    wchar_t folder[MAX_PATH];
    if (!result.empty() && SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_APPDATA, nullptr, 0, folder))) {
        result.push_back(fs::path(folder) / L"Microsoft/Windows/Themes/TranscodedWallpaper");
    }
    return result;
}

// Open the first of these pictures that can be shown.
inline Windows::Foundation::IAsyncOperation<Windows::Storage::Streams::IRandomAccessStream> open_picture(std::vector<fs::path> candidates) {
    for (const auto& path : candidates) try {
        Windows::Storage::Streams::IRandomAccessStream stream{nullptr};
        check_hresult(CreateRandomAccessStreamOnFile(path.c_str(), static_cast<DWORD>(Windows::Storage::FileAccessMode::Read),
            guid_of<Windows::Storage::Streams::IRandomAccessStream>(), put_abi(stream)));
        Media::Imaging::BitmapImage probe;
        probe.DecodePixelHeight(1);
        co_await probe.SetSourceAsync(stream.CloneStream());
        co_return stream;
    } catch (const hresult_error&) {}
    throw hresult_error(HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND));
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

// Turn an icon into a picture, and free it.
inline Media::ImageSource icon_picture(HICON icon, int size) {
    if (!icon) return nullptr;
    BITMAPINFO info{{sizeof(BITMAPINFOHEADER), size, -size, 1, 32, BI_RGB}};
    void* pixels = nullptr;
    auto dc = CreateCompatibleDC(nullptr);
    auto bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    Media::Imaging::WriteableBitmap image{nullptr};
    if (bitmap) {
        auto previous = SelectObject(dc, bitmap);
        if (DrawIconEx(dc, 0, 0, icon, size, size, 0, nullptr, DI_NORMAL)) {
            GdiFlush();
            image = Media::Imaging::WriteableBitmap(size, size);
            memcpy(image.PixelBuffer().data(), pixels, size_t(size) * size * 4);
        }
        SelectObject(dc, previous);
        DeleteObject(bitmap);
    }
    DeleteDC(dc);
    DestroyIcon(icon);
    return image;
}
// The app's own icon, drawn at the size it is shown in.
inline Media::ImageSource app_icon(int size) {
    return icon_picture(static_cast<HICON>(LoadImageW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(101), IMAGE_ICON, size, size, 0)), size);
}

inline Windows::Foundation::IAsyncOperation<ImageIcon> load_module_icon(fs::path path) {
    auto extension = path.extension().wstring();
    if (_wcsicmp(extension.c_str(), L".svg") && _wcsicmp(extension.c_str(), L".png") && _wcsicmp(extension.c_str(), L".ico")) {
        throw hresult_invalid_argument(L"Choose a supported image file.");
    }
    ImageIcon icon;
    icon.Width(20);
    icon.Height(20);
    if (_wcsicmp(extension.c_str(), L".ico") == 0) {
        // XAML would take the first size in the file, which is often the smallest.
        constexpr int size = 64;
        icon.Source(icon_picture(static_cast<HICON>(LoadImageW(nullptr, path.make_preferred().c_str(), IMAGE_ICON, size, size, LR_LOADFROMFILE)), size));
        if (!icon.Source()) throw hresult_invalid_argument(L"Windows could not open this icon.");
        co_return icon;
    }
    auto file = co_await Windows::Storage::StorageFile::GetFileFromPathAsync(path.make_preferred().wstring());
    auto stream = co_await file.OpenReadAsync();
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

// Replace a glyph with an image once it has loaded, unless something else took its place meanwhile.
inline fire_and_forget show_image(ContentPresenter target, fs::path path) {
    auto fallback = target.Content();
    try {
        auto image = co_await load_module_icon(std::move(path));
        if (target.Content() == fallback) target.Content(sidebar_icon({}, image.Source()));
    } catch (const hresult_error&) {}
}
inline fire_and_forget show_image(auto target, fs::path path) {
    auto fallback = target.Icon();
    try {
        auto image = co_await load_module_icon(std::move(path));
        if (target.Icon() == fallback) target.Icon(sidebar_icon({}, image.Source()));
    } catch (const hresult_error&) {}
}

// Let Windows enforce the minimum at the current monitor's DPI.
inline void minimum_size(HWND window, LPARAM param, int width, int height) {
    auto size = reinterpret_cast<MINMAXINFO*>(param);
    auto dpi = GetDpiForWindow(window);
    size->ptMinTrackSize = {MulDiv(width, dpi, 96), MulDiv(height, dpi, 96)};
}
}  // namespace kit::ui
