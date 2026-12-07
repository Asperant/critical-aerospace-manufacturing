// WP-VIS-002: C++ ONNX Runtime inference for Vision ONNX models.
//
// Input is a preprocessed float32 NCHW tensor (raw little-endian file) so that
// inference parity is measured independently of image decoding. Output is JSON:
//   classify: {"probabilities": [...]}
//   detect:   {"detections": [{"class", "score", "box": [x0, y0, x1, y1]}]} in input
//             pixel coordinates, after confidence filtering and per-class NMS.
// The postprocessing mirrors vision-service/training/parity.py; both are compared
// by the parity test.
#include <onnxruntime_cxx_api.h>

#include <algorithm>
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

// YOLO detect head output: [1, 4 + classes, anchors], boxes as cx, cy, w, h.
std::vector<Detection> postprocess(const float* out, int64_t rows, int64_t anchors, float conf, float iou_threshold) {
  const int64_t classes = rows - 4;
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
    candidates.push_back({best, score, {cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2}});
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

}  // namespace

int main(int argc, char** argv) {
  if (argc < 9) {
    std::cerr << "usage: ort_infer <model.onnx> <input.bin> <N> <C> <H> <W> <classify|detect> <out.json> [conf] [iou]\n";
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
    auto out_name = session.GetOutputNameAllocated(0, allocator);
    auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
    Ort::Value tensor = Ort::Value::CreateTensor<float>(memory, data.data(), count, shape.data(), shape.size());
    const char* in_names[] = {in_name.get()};
    const char* out_names[] = {out_name.get()};
    auto outputs = session.Run(Ort::RunOptions{nullptr}, in_names, &tensor, 1, out_names, 1);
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
      const auto dets = postprocess(out, out_shape[1], out_shape[2], conf, iou_threshold);
      std::fprintf(f, "{\"detections\": [");
      for (size_t i = 0; i < dets.size(); ++i) {
        const auto& d = dets[i];
        std::fprintf(f, "%s{\"class\": %d, \"score\": %.9g, \"box\": [%.9g, %.9g, %.9g, %.9g]}", i ? ", " : "", d.cls, d.score,
                     d.box[0], d.box[1], d.box[2], d.box[3]);
      }
      std::fprintf(f, "]}\n");
    } else {
      std::fclose(f);
      throw std::runtime_error("mode must be classify or detect");
    }
    std::fclose(f);
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 1;
  }
  return 0;
}
