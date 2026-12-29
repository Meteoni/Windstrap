// SPDX-License-Identifier: GPL-3.0-only
#include "authoring.hpp"
#include <iostream>

int wmain(int argc, wchar_t** argv) {
    try {
        const auto root = kit::executable_directory();
        if (argc == 3 && std::wstring_view(argv[1]) == L"--inspect") {
            std::cout << kit::parse_source(root / L"authoring", kit::read_file(argv[2])).dump(2) << '\n';
            return 0;
        }
        if (argc != 2) {
            std::cerr << "Usage: Bundle.exe <project.json> | --inspect <source.wh.cpp>\n";
            return 2;
        }
        auto project = kit::fs::absolute(argv[1]);
        kit::bundle(kit::load_json(project), project.parent_path(), root, kit::default_compiler(root.parent_path() / L"data"),
            [](auto progress) { std::cout << kit::utf8(progress) << '\n'; });
        return 0;
    } catch (const kit::ModuleBuildError& error) {
        std::cerr << error.what() << "\nBuild log: " << kit::utf8(error.log.wstring()) << '\n';
        return 1;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
