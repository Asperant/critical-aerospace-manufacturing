// WP-VIS-002/003: C++ ONNX Runtime inference for Vision ONNX models.
//
// Input is a preprocessed float32 NCHW tensor (raw little-endian file) so that
// inference parity is measured independently of image decoding. Output is JSON:
//   classify: {"probabilities": [...]}
//   detect:   {"detections": [{"class", "score", "box": [x0, y0, x1, y1]}]} in input
//             pixel coordinates, after confidence filtering and per-class NMS.
//   segment:  detections as above plus "mask_pixels" per instance and "union_rle":
//             run lengths (alternating 0/1, starting with 0) of the row-major union
//             of instance masks at input resolution (training/segment.py rules).
//   raw:      {"outputs": [{"shape": [...], "values": [...]}]} for every model output
//             (anomaly model: score and anomaly map).
// The postprocessing mirrors vision-service/training/{evaluate,segment}.py; both are
// compared by the parity test.
#include <onnxruntime_cxx_api.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <array>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

struct Detection {
  int cls;
  float score;
  std::array<float, 4> box;  // x0, y0, x1, y1
  int64_t anchor;
};

std::vector<float> read_tensor(const std::string& path, size_t count) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw std::runtime_error("cannot open input tensor");
  std::vector<float> data(count);
  in.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(count * sizeof(float)));
  if (static_cast<size_t>(in.gcount()) != count * sizeof(float)) throw std::runtime_error("input tensor size mismatch");
  return data;
}

float iou(const std::array<float, 4>& a, const std::array<float, 4>& b) {
  const float ix = std::max(0.0f, std::min(a[2], b[2]) - std::max(a[0], b[0]));
  const float iy = std::max(0.0f, std::min(a[3], b[3]) - std::max(a[1], b[1]));
  const float inter = ix * iy;
  const float area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter;
  return area > 0.0f ? inter / area : 0.0f;
}

// YOLO head output: [1, 4 + classes (+ mask coefficients), anchors], boxes as cx, cy, w, h.
std::vector<Detection> postprocess(const float* out, int64_t classes, int64_t anchors, float conf, float iou_threshold) {
  std::vector<Detection> candidates;
  for (int64_t a = 0; a < anchors; ++a) {
    int best = 0;
    float score = out[4 * anchors + a];
    for (int64_t c = 1; c < classes; ++c) {
      const float s = out[(4 + c) * anchors + a];
      if (s > score) { score = s; best = static_cast<int>(c); }
    }
    if (score < conf) continue;
    const float cx = out[a], cy = out[anchors + a], w = out[2 * anchors + a], h = out[3 * anchors + a];
    candidates.push_back({best, score, {cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2}, a});
  }
  std::stable_sort(candidates.begin(), candidates.end(), [](const Detection& x, const Detection& y) { return x.score > y.score; });
  std::vector<Detection> kept;
  for (const auto& d : candidates) {
    bool suppressed = false;
    for (const auto& k : kept) {
      if (k.cls == d.cls && iou(k.box, d.box) > iou_threshold) { suppressed = true; break; }
    }
    if (!suppressed) kept.push_back(d);
  }
  return kept;
}

// Bilinear resize with half-pixel centres and edge clamping (cv2 INTER_LINEAR for float).
std::vector<float> resize_bilinear(const std::vector<float>& src, int64_t sh, int64_t sw, int64_t dh, int64_t dw) {
  std::vector<float> dst(static_cast<size_t>(dh * dw));
  const double fy = static_cast<double>(sh) / dh, fx = static_cast<double>(sw) / dw;
  for (int64_t y = 0; y < dh; ++y) {
    double sy = (y + 0.5) * fy - 0.5;
    int64_t y0 = static_cast<int64_t>(std::floor(sy));
    double wy = sy - y0;
    if (y0 < 0) { y0 = 0; wy = 0; }
    if (y0 >= sh - 1) { y0 = sh - 1; wy = 0; }
    const int64_t y1 = std::min(y0 + 1, sh - 1);
    for (int64_t x = 0; x < dw; ++x) {
      double sx = (x + 0.5) * fx - 0.5;
      int64_t x0 = static_cast<int64_t>(std::floor(sx));
      double wx = sx - x0;
      if (x0 < 0) { x0 = 0; wx = 0; }
      if (x0 >= sw - 1) { x0 = sw - 1; wx = 0; }
      const int64_t x1 = std::min(x0 + 1, sw - 1);
      const double top = src[y0 * sw + x0] * (1 - wx) + src[y0 * sw + x1] * wx;
      const double bottom = src[y1 * sw + x0] * (1 - wx) + src[y1 * sw + x1] * wx;
      dst[y * dw + x] = static_cast<float>(top * (1 - wy) + bottom * wy);
    }
  }
  return dst;
}

void write_detection(std::FILE* f, const Detection& d, bool first) {
  std::fprintf(f, "%s{\"class\": %d, \"score\": %.9g, \"box\": [%.9g, %.9g, %.9g, %.9g]", first ? "" : ", ", d.cls, d.score,
               d.box[0], d.box[1], d.box[2], d.box[3]);
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 9) {
    std::cerr << "usage: ort_infer <model.onnx> <input.bin> <N> <C> <H> <W> <classify|detect|segment|raw> <out.json> [conf] [iou]\n";
    return 2;
  }
  try {
    const std::string model = argv[1], input = argv[2], mode = argv[7], out_path = argv[8];
    const std::array<int64_t, 4> shape{std::stoll(argv[3]), std::stoll(argv[4]), std::stoll(argv[5]), std::stoll(argv[6])};
    const float conf = argc > 9 ? std::stof(argv[9]) : 0.25f;
    const float iou_threshold = argc > 10 ? std::stof(argv[10]) : 0.7f;
    const size_t count = static_cast<size_t>(shape[0] * shape[1] * shape[2] * shape[3]);
    std::vector<float> data = read_tensor(input, count);

    Ort::Env env(ORT_LOGGING_LEVEL_WARNING, "vision-ort-infer");
    Ort::SessionOptions options;
    options.SetIntraOpNumThreads(1);
    options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
    Ort::Session session(env, model.c_str(), options);
    Ort::AllocatorWithDefaultOptions allocator;
    auto in_name = session.GetInputNameAllocated(0, allocator);
    std::vector<Ort::AllocatedStringPtr> out_name_holders;
    std::vector<const char*> out_names;
    for (size_t i = 0; i < session.GetOutputCount(); ++i) {
      out_name_holders.push_back(session.GetOutputNameAllocated(i, allocator));
      out_names.push_back(out_name_holders.back().get());
    }
    auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
    Ort::Value tensor = Ort::Value::CreateTensor<float>(memory, data.data(), count, shape.data(), shape.size());
    const char* in_names[] = {in_name.get()};
    auto outputs = session.Run(Ort::RunOptions{nullptr}, in_names, &tensor, 1, out_names.data(), out_names.size());
    const auto out_shape = outputs[0].GetTensorTypeAndShapeInfo().GetShape();
    const float* out = outputs[0].GetTensorData<float>();

    std::FILE* f = std::fopen(out_path.c_str(), "w");
    if (!f) throw std::runtime_error("cannot open output");
    if (mode == "classify") {
      const int64_t n = out_shape.back();
      std::fprintf(f, "{\"probabilities\": [");
      for (int64_t i = 0; i < n; ++i) std::fprintf(f, "%s%.9g", i ? ", " : "", out[i]);
      std::fprintf(f, "]}\n");
    } else if (mode == "detect") {
      if (out_shape.size() != 3) throw std::runtime_error("detect output must be [1, 4+classes, anchors]");
      const auto dets = postprocess(out, out_shape[1] - 4, out_shape[2], conf, iou_threshold);
      std::fprintf(f, "{\"detections\": [");
      for (size_t i = 0; i < dets.size(); ++i) {
        write_detection(f, dets[i], i == 0);
        std::fprintf(f, "}");
      }
      std::fprintf(f, "]}\n");
    } else if (mode == "segment") {
      if (outputs.size() != 2 || out_shape.size() != 3) throw std::runtime_error("segment needs [1, 4+classes+nm, anchors] and prototypes");
      const auto proto_shape = outputs[1].GetTensorTypeAndShapeInfo().GetShape();
      const int64_t nm = proto_shape[1], ph = proto_shape[2], pw = proto_shape[3];
      const int64_t anchors = out_shape[2], classes = out_shape[1] - 4 - nm;
      const int64_t in_h = shape[2], in_w = shape[3];
      const float* protos = outputs[1].GetTensorData<float>();
      const auto dets = postprocess(out, classes, anchors, conf, iou_threshold);
      std::vector<uint8_t> union_mask(static_cast<size_t>(in_h * in_w), 0);
      std::fprintf(f, "{\"detections\": [");
      for (size_t i = 0; i < dets.size(); ++i) {
        const auto& d = dets[i];
        std::vector<float> logits(static_cast<size_t>(ph * pw), 0.0f);
        for (int64_t k = 0; k < nm; ++k) {
          const float c = out[(4 + classes + k) * anchors + d.anchor];
          const float* p = protos + k * ph * pw;
          for (int64_t j = 0; j < ph * pw; ++j) logits[j] += c * p[j];
        }
        const auto up = resize_bilinear(logits, ph, pw, in_h, in_w);
        int64_t pixels = 0;
        for (int64_t y = 0; y < in_h; ++y) {
          for (int64_t x = 0; x < in_w; ++x) {
            const double cx = x + 0.5, cy = y + 0.5;
            if (up[y * in_w + x] > 0.0f && cx >= d.box[0] && cx < d.box[2] && cy >= d.box[1] && cy < d.box[3]) {
              ++pixels;
              union_mask[y * in_w + x] = 1;
            }
          }
        }
        write_detection(f, d, i == 0);
        std::fprintf(f, ", \"mask_pixels\": %lld}", static_cast<long long>(pixels));
      }
      std::fprintf(f, "], \"union_rle\": [");
      uint8_t current = 0;
      int64_t run = 0;
      bool first = true;
      for (const uint8_t v : union_mask) {
        if (v != current) {
          std::fprintf(f, "%s%lld", first ? "" : ", ", static_cast<long long>(run));
          first = false;
          current = v;
          run = 0;
        }
        ++run;
      }
      std::fprintf(f, "%s%lld]}\n", first ? "" : ", ", static_cast<long long>(run));
    } else if (mode == "raw") {
      std::fprintf(f, "{\"outputs\": [");
      for (size_t o = 0; o < outputs.size(); ++o) {
        const auto info = outputs[o].GetTensorTypeAndShapeInfo();
        const auto s = info.GetShape();
        const float* v = outputs[o].GetTensorData<float>();
        std::fprintf(f, "%s{\"shape\": [", o ? ", " : "");
        for (size_t k = 0; k < s.size(); ++k) std::fprintf(f, "%s%lld", k ? ", " : "", static_cast<long long>(s[k]));
        std::fprintf(f, "], \"values\": [");
        const size_t n = info.GetElementCount();
        for (size_t k = 0; k < n; ++k) std::fprintf(f, "%s%.9g", k ? ", " : "", v[k]);
        std::fprintf(f, "]}");
      }
      std::fprintf(f, "]}\n");
    } else {
      std::fclose(f);
      throw std::runtime_error("mode must be classify, detect, segment or raw");
    }
    std::fclose(f);
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 1;
  }
  return 0;
}
