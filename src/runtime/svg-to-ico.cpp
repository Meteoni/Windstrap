// SPDX-License-Identifier: GPL-3.0-only
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d2d1_3.h>
#include <d3d11.h>
#include <wincodec.h>
#include <wrl/client.h>
#include <shlwapi.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <vector>

using Microsoft::WRL::ComPtr;

static void check(HRESULT result, const char* operation) {
    if (FAILED(result)) {
        char error[16];
        sprintf_s(error, "0x%08lX", static_cast<unsigned long>(result));
        throw std::runtime_error(std::string(operation) + " (" + error + ")");
    }
}

#pragma pack(push, 1)
struct IconHeader { WORD zero, type, count; };
struct IconEntry { BYTE width, height, colors, zero; WORD planes, depth; DWORD bytes, offset; };
#pragma pack(pop)

static void convert(PCWSTR input, PCWSTR ico) {
    ComPtr<ID3D11Device> d3d;
    check(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
        nullptr, 0, D3D11_SDK_VERSION, &d3d, nullptr, nullptr), "Initialize the Windows SVG renderer");
    ComPtr<IDXGIDevice> dxgi;
    check(d3d.As(&dxgi), "Open the render device");
    ComPtr<ID2D1Factory1> factory;
    check(D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, factory.GetAddressOf()), "Create Direct2D factory");
    ComPtr<ID2D1Device> device;
    check(factory->CreateDevice(dxgi.Get(), &device), "Create Direct2D device");
    ComPtr<ID2D1DeviceContext> context;
    check(device->CreateDeviceContext(D2D1_DEVICE_CONTEXT_OPTIONS_NONE, &context), "Create Direct2D context");
    ComPtr<ID2D1DeviceContext5> renderer;
    check(context.As(&renderer), "Open the Direct2D SVG renderer");
    ComPtr<IWICImagingFactory> imaging;
    check(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&imaging)), "Open Windows Imaging Component");
    ComPtr<ID2D1SvgDocument> document;
    ComPtr<ID2D1Bitmap1> picture;
    D2D1_SIZE_F natural{256, 256};
    if (_wcsicmp(PathFindExtensionW(input), L".svg") == 0) {
        ComPtr<IStream> source;
        check(SHCreateStreamOnFileEx(input, STGM_READ | STGM_SHARE_DENY_WRITE, 0, FALSE, nullptr, &source), "Open SVG icon file");
        check(renderer->CreateSvgDocument(source.Get(), natural, &document), "Read static SVG icon");
        ComPtr<ID2D1SvgElement> root;
        document->GetRoot(&root);
        D2D1_SVG_VIEWBOX view_box{};
        if (SUCCEEDED(root->GetAttributeValue(L"viewBox", D2D1_SVG_ATTRIBUTE_POD_TYPE_VIEWBOX, &view_box, sizeof(view_box))) &&
            view_box.width > 0 && view_box.height > 0) natural = {view_box.width, view_box.height};
        D2D1_SVG_LENGTH width{}, height{};
        if (SUCCEEDED(root->GetAttributeValue(L"width", D2D1_SVG_ATTRIBUTE_POD_TYPE_LENGTH, &width, sizeof(width))) &&
            SUCCEEDED(root->GetAttributeValue(L"height", D2D1_SVG_ATTRIBUTE_POD_TYPE_LENGTH, &height, sizeof(height))) &&
            width.units == D2D1_SVG_LENGTH_UNITS_NUMBER && height.units == D2D1_SVG_LENGTH_UNITS_NUMBER &&
            width.value > 0 && height.value > 0) natural = {width.value, height.value};
        if (!std::isfinite(natural.width) || !std::isfinite(natural.height)) throw std::runtime_error("Invalid SVG icon viewport");
        check(document->SetViewportSize(natural), "Set SVG icon viewport");
    } else {
        ComPtr<IWICBitmapDecoder> decoder;
        check(imaging->CreateDecoderFromFilename(input, nullptr, GENERIC_READ, WICDecodeMetadataCacheOnDemand, &decoder), "Open icon image");
        ComPtr<IWICBitmapFrameDecode> frame;
        check(decoder->GetFrame(0, &frame), "Read icon image");
        ComPtr<IWICFormatConverter> pixels;
        check(imaging->CreateFormatConverter(&pixels), "Create icon image converter");
        check(pixels->Initialize(frame.Get(), GUID_WICPixelFormat32bppPBGRA, WICBitmapDitherTypeNone, nullptr, 0, WICBitmapPaletteTypeCustom), "Convert icon image");
        const auto properties = D2D1::BitmapProperties1(D2D1_BITMAP_OPTIONS_NONE, D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_PREMULTIPLIED), 96, 96);
        check(context->CreateBitmapFromWicBitmap(pixels.Get(), &properties, &picture), "Load icon image");
        natural = picture->GetSize();
    }

    constexpr std::array<unsigned, 9> sizes{16, 20, 24, 32, 40, 48, 64, 128, 256};
    std::array<IconEntry, sizes.size()> entries{};
    std::array<std::vector<BYTE>, sizes.size()> images;
    DWORD offset = sizeof(IconHeader) + sizeof(entries);
    for (size_t index = 0; index < sizes.size(); ++index) {
        auto size = sizes[index];
        auto format = D2D1::PixelFormat(DXGI_FORMAT_B8G8R8A8_UNORM, D2D1_ALPHA_MODE_PREMULTIPLIED);
        auto settings = D2D1::BitmapProperties1(D2D1_BITMAP_OPTIONS_TARGET, format, 96, 96);
        ComPtr<ID2D1Bitmap1> target;
        check(context->CreateBitmap({size, size}, nullptr, 0, &settings, &target), "Create icon render target");
        context->SetTarget(target.Get());
        const auto scale = (std::min)(size / natural.width, size / natural.height);
        context->SetTransform(D2D1::Matrix3x2F::Scale(scale, scale) *
            D2D1::Matrix3x2F::Translation((size - scale * natural.width) / 2, (size - scale * natural.height) / 2));
        context->BeginDraw();
        context->Clear(D2D1::ColorF(0, 0));
        if (document) renderer->DrawSvgDocument(document.Get());
        else context->DrawBitmap(picture.Get(), nullptr, 1, D2D1_INTERPOLATION_MODE_HIGH_QUALITY_CUBIC);
        check(context->EndDraw(), "Render icon");
        context->SetTarget(nullptr);

        settings.bitmapOptions = D2D1_BITMAP_OPTIONS_CPU_READ | D2D1_BITMAP_OPTIONS_CANNOT_DRAW;
        ComPtr<ID2D1Bitmap1> bitmap;
        check(context->CreateBitmap({size, size}, nullptr, 0, &settings, &bitmap), "Create icon pixels");
        check(bitmap->CopyFromBitmap(nullptr, target.Get(), nullptr), "Copy icon pixels");
        D2D1_MAPPED_RECT pixels{};
        check(bitmap->Map(D2D1_MAP_OPTIONS_READ, &pixels), "Read icon pixels");
        std::vector<BYTE> bgra(size * size * 4);
        for (unsigned y = 0; y < size; ++y) for (unsigned x = 0; x < size; ++x) {
            const auto* pixel = pixels.bits + y * pixels.pitch + x * 4;
            auto* result = bgra.data() + (y * size + x) * 4;
            result[3] = pixel[3];
            for (unsigned channel = 0; channel < 3; ++channel) {
                result[channel] = pixel[3] ? static_cast<BYTE>((std::min)(255, (pixel[channel] * 255 + pixel[3] / 2) / pixel[3])) : 0;
            }
        }
        bitmap->Unmap();

        ComPtr<IStream> png;
        check(CreateStreamOnHGlobal(nullptr, TRUE, &png), "Create icon PNG stream");
        ComPtr<IWICBitmapEncoder> encoder;
        check(imaging->CreateEncoder(GUID_ContainerFormatPng, nullptr, &encoder), "Create icon PNG encoder");
        check(encoder->Initialize(png.Get(), WICBitmapEncoderNoCache), "Initialize icon PNG encoder");
        ComPtr<IWICBitmapFrameEncode> frame;
        check(encoder->CreateNewFrame(&frame, nullptr), "Create icon PNG frame");
        check(frame->Initialize(nullptr), "Initialize icon PNG frame");
        check(frame->SetSize(size, size), "Size icon PNG frame");
        auto pixel_format = GUID_WICPixelFormat32bppBGRA;
        check(frame->SetPixelFormat(&pixel_format), "Set icon PNG transparency");
        check(frame->WritePixels(size, size * 4, static_cast<UINT>(bgra.size()), bgra.data()), "Encode icon PNG frame");
        check(frame->Commit(), "Save icon PNG frame");
        check(encoder->Commit(), "Save icon PNG stream");
        STATSTG info{};
        check(png->Stat(&info, STATFLAG_NONAME), "Measure icon PNG");
        check(png->Seek({}, STREAM_SEEK_SET, nullptr), "Rewind icon PNG stream");
        auto length = info.cbSize.LowPart;
        auto& image = images[index];
        image.resize(length);
        ULONG read = 0;
        check(png->Read(image.data(), length, &read), "Read encoded icon PNG");
        if (read != length) throw std::runtime_error("Incomplete icon image");
        entries[index] = {static_cast<BYTE>(size), static_cast<BYTE>(size), 0, 0, 1, 32, length, offset};
        offset += length;
    }

    std::ofstream output(std::filesystem::path(ico), std::ios::binary | std::ios::trunc);
    output.exceptions(std::ios::badbit | std::ios::failbit);
    const IconHeader header{0, 1, static_cast<WORD>(sizes.size())};
    output.write(reinterpret_cast<const char*>(&header), sizeof(header));
    output.write(reinterpret_cast<const char*>(entries.data()), sizeof(entries));
    for (const auto& image : images) output.write(reinterpret_cast<const char*>(image.data()), image.size());
    output.close();
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 3) return 2;
    const auto initialized = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    int exit = 0;
    try { check(initialized, "Initialize COM"); convert(argv[1], argv[2]); }
    catch (const std::exception& error) { fprintf(stderr, "%s\n", error.what()); exit = 1; }
    if (SUCCEEDED(initialized)) CoUninitialize();
    return exit;
}
