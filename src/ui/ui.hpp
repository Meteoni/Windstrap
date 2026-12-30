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
#include <winrt/Microsoft.UI.Input.h>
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
#include <map>
#include <memory>

namespace kit::ui {
// The folder with the app's program and `data`. The libraries of Windstrap itself aren't in a folder for each build.
inline fs::path app_folder() {
    const auto internal = executable_directory().parent_path().parent_path();
#ifdef WINDSTRAP_BUNDLER
    return internal;
#else
    return internal.parent_path();
#endif
}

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
    title_bar.IsTabStop(false); // The focus would be invisible there.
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
        // The title bar leaves less room than there is. It cuts off content that needs more, and shows and hides the title in turns while the window is resized.
        window.SizeChanged([title_bar, content = title_content.as<FrameworkElement>(), title = window.Title()](auto&&, WindowSizeChangedEventArgs const& event) {
            const bool narrow = event.Size().Width < 660;
            title_bar.Title(narrow ? hstring() : title);
            content.Width(std::clamp(event.Size().Width - (narrow ? 402.0 : 496.0), 150.0, 300.0));
        });
        // The title bar centers its content beside the title. Move it to the center of the window where there's room.
        // A margin would do that too, but the title bar counts it as content, and hides the title for it.
        const Media::TranslateTransform offset;
        title_content.RenderTransform(offset);
        const auto input = Microsoft::UI::Input::InputNonClientPointerSource::GetForWindowId(window.AppWindow().Id());
        const auto centering = title_bar.LayoutUpdated([offset, input, weak_bar = weak_ref(title_bar), weak_content = weak_ref(title_content.as<FrameworkElement>())](auto&&, auto&&) {
            const auto bar = weak_bar.get();
            const auto content = weak_content.get();
            if (!bar || !content || !content.ActualWidth()) return;
            Windows::Foundation::Rect place;
            try { place = content.TransformToVisual(bar).TransformBounds({0, 0, static_cast<float>(content.ActualWidth()), static_cast<float>(content.ActualHeight())}); }
            catch (const hresult_error&) { return; } // The window is closing, and its parts are no longer connected.
            const double left = place.X - offset.X(), wanted = (std::max)(left, (bar.ActualWidth() - place.Width) / 2);
            if (std::abs(wanted - place.X) > 0.5) offset.X(wanted - left);
            // The title bar only lets the mouse through to where its content was before.
            using Microsoft::UI::Input::NonClientRegionKind;
            const auto pixels = [scale = bar.XamlRoot().RasterizationScale()](double value) { return static_cast<int32_t>(std::lround(value * scale)); };
            const Windows::Graphics::RectInt32 area{pixels(left + offset.X()), pixels(place.Y), pixels(place.Width), pixels(place.Height)};
            const auto known = input.GetRegionRects(NonClientRegionKind::Passthrough);
            if (known.size() != 1 || known[0] != area) input.SetRegionRects(NonClientRegionKind::Passthrough, {area});
        });
        window.Closed([title_bar, centering](auto&&, auto&&) { title_bar.LayoutUpdated(centering); }); // The layout still changes while the window goes away.
        window.AppWindow().TitleBar().PreferredHeightOption(Microsoft::UI::Windowing::TitleBarHeightOption::Tall);
    }
    window.AppWindow().TitleBar().PreferredTheme(Microsoft::UI::Windowing::TitleBarTheme::UseDefaultAppMode); // The caption buttons keep their colors otherwise.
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

// Color an element with brushes of the Windows theme. A brush that is looked up in code would keep its colors when the theme changes.
// This replaces the element's style, and colors set on the element itself would hide it.
inline void set_brushes(const FrameworkElement& element, std::initializer_list<std::pair<std::wstring_view, std::wstring_view>> brushes) {
    static std::map<std::wstring, Style> styles;
    const std::wstring name(get_class_name(element));
    const auto type = name.substr(name.rfind(L'.') + 1);
    auto xaml = LR"(<Style xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" TargetType=")" + type + L'"';
    if (type == L"Button") xaml += LR"( BasedOn="{StaticResource DefaultButtonStyle}")";
    xaml += L'>';
    for (const auto& [property, brush] : brushes) {
        xaml += LR"(<Setter Property=")" + std::wstring(property) + LR"(" Value="{ThemeResource )" + std::wstring(brush) + LR"(}"/>)";
    }
    auto& style = styles.try_emplace(xaml, nullptr).first->second;
    if (!style) style = Markup::XamlReader::Load(xaml + L"</Style>").as<Style>();
    element.Style(style);
}

inline TextBlock secondary(std::wstring_view text) {
    auto block = paragraph(text);
    block.FontSize(13);
    set_brushes(block, {{L"Foreground", L"TextFillColorSecondaryBrush"}});
    return block;
}

inline Border card(UIElement const& contents, Thickness padding = {0, 1, 0, 1}, std::wstring_view background = L"CardBackgroundFillColorDefaultBrush") {
    Border border;
    set_brushes(border, {{L"Background", background}, {L"BorderBrush", L"CardStrokeColorDefaultBrush"}});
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

inline Grid columns(std::initializer_list<GridUnitType> units) {
    Grid grid;
    for (auto unit : units) {
        ColumnDefinition column;
        column.Width({1, unit});
        grid.ColumnDefinitions().Append(column);
    }
    return grid;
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

// A question, or a message if there is nothing to agree to.
inline ContentDialog dialog_with(const XamlRoot& root, const hstring& title, const hstring& detail, const hstring& yes, const hstring& no,
    ContentDialogButton preferred = ContentDialogButton::Close) {
    ContentDialog dialog;
    dialog.XamlRoot(root);
    dialog.Title(box_value(title));
    if (!detail.empty()) dialog.Content(paragraph(detail));
    dialog.PrimaryButtonText(yes);
    dialog.CloseButtonText(no);
    dialog.DefaultButton(preferred);
    return dialog;
}

// Ask a question. Escape, and another dialog that is already open, count as no.
inline Windows::Foundation::IAsyncOperation<bool> confirm(XamlRoot root, hstring title, hstring detail, hstring yes, hstring no) {
    try { co_return co_await dialog_with(root, title, detail, yes, no).ShowAsync() == ContentDialogResult::Primary; }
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

inline TextBlock sidebar_caption(const hstring& text) {
    TextBlock caption;
    caption.Text(text);
    caption.TextTrimming(TextTrimming::CharacterEllipsis);
    caption.Margin({0, 3, 0, 3}); // Lets the item grow with a large text size, which would cut off the text otherwise.
    return caption;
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
