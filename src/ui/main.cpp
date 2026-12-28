// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include <winrt/Microsoft.UI.Xaml.XamlTypeInfo.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.UI.Xaml.Interop.h>

namespace kit::ui {
void show_application();

void startup_trace(std::string_view message) {
    if (!GetEnvironmentVariableW(L"WINDHAWK_KIT_STARTUP_LOG", nullptr, 0)) return;
    try {
        auto data = executable_directory().parent_path().parent_path() / L"data";
        fs::create_directories(data);
        std::ofstream stream(data / L"winui-startup.log", std::ios::app | std::ios::binary);
        stream << message << '\n';
    } catch (const std::exception&) {}
}

// XAML does not let a message box run on its thread while the app is starting.
static void show_error(const std::wstring& message) {
    std::thread([&] { MessageBoxW(nullptr, message.c_str(), executable_path().stem().c_str(), MB_ICONERROR); }).join();
}

struct KitApp : ApplicationT<KitApp, Markup::IXamlMetadataProvider> {
    XamlTypeInfo::XamlControlsXamlMetaDataProvider control_types;

    Markup::IXamlType GetXamlType(const Windows::UI::Xaml::Interop::TypeName& type) {
        return control_types.GetXamlType(type);
    }
    Markup::IXamlType GetXamlType(const hstring& name) { return control_types.GetXamlType(name); }
    com_array<Markup::XmlnsDefinition> GetXmlnsDefinitions() { return control_types.GetXmlnsDefinitions(); }

    void OnLaunched(const LaunchActivatedEventArgs&) {
        try {
            startup_trace("Installing XAML control resources");
            auto dictionaries = Resources().MergedDictionaries();
            dictionaries.Append(XamlControlsResources());
            ResourceDictionary compact;
            compact.Source(Windows::Foundation::Uri(L"ms-appx:///Microsoft.UI.Xaml/DensityStyles/Compact.xaml"));
            dictionaries.Append(compact);
            // TextBox, AutoSuggestBox and NumberBox share the native input padding resource.
            Resources().Insert(box_value(L"TextControlThemePadding"), box_value(single_line_padding));
            // The compact sizes make a ComboBox shorter than the buttons and text boxes beside it.
            Resources().Insert(box_value(L"ComboBoxMinHeight"), box_value(32.0));
            startup_trace("Launching window");
            show_application();
        } catch (const hresult_error& error) {
            startup_trace(utf8(error.message()));
            show_error(std::wstring(error.message()));
            Exit();
        } catch (const std::exception& error) {
            startup_trace(error.what());
            show_error(wide(error.what()));
            Exit();
        }
    }
};
}  // namespace kit::ui

extern "C" HRESULT __stdcall WindowsAppRuntime_EnsureIsLoaded();

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    try {
        kit::ui::startup_trace("Loading app-local Windows App SDK");
        winrt::check_hresult(WindowsAppRuntime_EnsureIsLoaded());
        winrt::init_apartment(winrt::apartment_type::single_threaded);
        kit::ui::startup_trace("Starting WinUI");
        winrt::Microsoft::UI::Xaml::Application::Start([](auto&&) {
            kit::ui::startup_trace("Creating WinUI application");
            winrt::make<kit::ui::KitApp>();
        });
        return 0;
    } catch (const winrt::hresult_error& error) {
        kit::ui::startup_trace(kit::utf8(error.message()));
        MessageBoxW(nullptr, error.message().c_str(), kit::executable_path().stem().c_str(), MB_ICONERROR);
        return 1;
    }
}
