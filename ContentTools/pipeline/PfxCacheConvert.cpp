// PfxCacheConvert.cpp — 见 PfxCacheConvert.h。
//
// Alembic 对象遍历：优先 IPoints（Houdini 点缓存），退化取固定拓扑 IPolyMesh。
// 帧号来自 sample time * fps，保留时间间隙；采样时应用 IXform 的 world affine 链。
// .pcache 布局（小端，与 Engine/ParticleFX/interop/GeometryCache.h 契约一致）：
//   "PCH1" | u32 frame_count | u32 point_count | u32 frame_ids[N] | f32 points[N*count*3]

#include "PfxCacheConvert.h"

#include <Alembic/AbcCoreOgawa/All.h>
#include <Alembic/AbcGeom/All.h>

#include <cstdio>
#include <cstring>
#include <cstdint>
#include <cmath>
#include <atomic>
#include <limits>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <process.h>
#include <io.h>
#else
#include <unistd.h>
#include <sys/types.h>
#endif

using u32 = std::uint32_t;
using f32 = float;

namespace pfx_convert {

namespace {

namespace AbcG = Alembic::AbcGeom;
namespace AbcC = Alembic::AbcCoreOgawa;

std::string temporary_path(const char* path) {
    static std::atomic<unsigned long> sequence{ 0 };
#ifdef _WIN32
    const unsigned long process_id = (unsigned long)_getpid();
#else
    const unsigned long process_id = (unsigned long)getpid();
#endif
    return std::string(path) + ".tmp." + std::to_string(process_id) + "." +
           std::to_string(sequence.fetch_add(1, std::memory_order_relaxed));
}

bool replace_file(const std::string& temporary, const char* destination) {
#ifdef _WIN32
    return MoveFileExA(temporary.c_str(), destination, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
#else
    return std::rename(temporary.c_str(), destination) == 0;
#endif
}

bool write_pcache_file(const char* path, u32 point_count, const std::vector<u32>& frame_ids,
                       const std::vector<float>& data, std::string& err) {
    if (!path || !path[0]) { err = "empty pcache output path"; return false; }
    if (point_count == 0 || frame_ids.empty() ||
        frame_ids.size() > std::numeric_limits<u32>::max() ||
        point_count > std::numeric_limits<size_t>::max() / 3 / frame_ids.size() ||
        data.size() != (size_t)point_count * 3 * frame_ids.size()) {
        err = "invalid pcache dimensions";
        return false;
    }
    for (size_t i = 0; i < frame_ids.size(); ++i) {
        if (i > 0 && frame_ids[i] <= frame_ids[i - 1]) { err = "pcache frame IDs are not increasing"; return false; }
    }
    for (float value : data) {
        if (!std::isfinite(value)) { err = "pcache contains non-finite position"; return false; }
    }
    const std::string temporary = temporary_path(path);
    FILE* f = std::fopen(temporary.c_str(), "wb");
    if (!f) {
        err = std::string("cannot write '") + temporary + "'";
        return false;
    }
    const u32 frame_count = (u32)frame_ids.size();
    bool ok = std::fwrite("PCH1", 1, 4, f) == 4 &&
              std::fwrite(&frame_count, sizeof(u32), 1, f) == 1 &&
              std::fwrite(&point_count, sizeof(u32), 1, f) == 1 &&
              std::fwrite(frame_ids.data(), sizeof(u32), frame_ids.size(), f) == frame_ids.size() &&
              (data.empty() || std::fwrite(data.data(), sizeof(f32), data.size(), f) == data.size());
    if (std::fflush(f) != 0) ok = false;
    if (std::fclose(f) != 0) ok = false;
    if (!ok) {
        std::remove(temporary.c_str()); err = "failed writing pcache temporary file"; return false;
    }
    if (!replace_file(temporary, path)) {
        std::remove(temporary.c_str()); err = "failed replacing pcache output"; return false;
    }
    return true;
}

bool finite_affine(const Imath::M44d& matrix) {
    for (int row = 0; row < 4; ++row)
        for (int column = 0; column < 4; ++column)
            if (!std::isfinite(matrix[row][column])) return false;
    constexpr double epsilon = 1e-10;
    return std::abs(matrix[0][3]) <= epsilon && std::abs(matrix[1][3]) <= epsilon &&
           std::abs(matrix[2][3]) <= epsilon && std::abs(matrix[3][3] - 1.0) <= epsilon;
}

bool sample_world_transform(const std::vector<AbcG::IXform>& chain, double seconds,
                            Imath::M44d& world) {
    world.makeIdentity();
    const AbcG::ISampleSelector selector(seconds, AbcG::ISampleSelector::kNearIndex);
    for (const AbcG::IXform& xform : chain) {
        if (!xform || !xform.getSchema().valid()) return false;
        const AbcG::XformSample sample = xform.getSchema().getValue(selector);
        const Imath::M44d local = sample.getMatrix();
        if (!finite_affine(local)) return false;
        // Alembic uses Imath row vectors: point * local * parent. A transform
        // that disables inheritance starts a new world-space chain here.
        world = sample.getInheritsXforms() ? local * world : local;
        if (!finite_affine(world)) return false;
    }
    return true;
}

bool transform_point(const Imath::V3f& point, const Imath::M44d& matrix,
                     float& x, float& y, float& z) {
    const double tx = double(point.x) * matrix[0][0] + double(point.y) * matrix[1][0] +
                      double(point.z) * matrix[2][0] + matrix[3][0];
    const double ty = double(point.x) * matrix[0][1] + double(point.y) * matrix[1][1] +
                      double(point.z) * matrix[2][1] + matrix[3][1];
    const double tz = double(point.x) * matrix[0][2] + double(point.y) * matrix[1][2] +
                      double(point.z) * matrix[2][2] + matrix[3][2];
    if (!std::isfinite(tx) || !std::isfinite(ty) || !std::isfinite(tz) ||
        std::abs(tx) > std::numeric_limits<float>::max() ||
        std::abs(ty) > std::numeric_limits<float>::max() ||
        std::abs(tz) > std::numeric_limits<float>::max()) return false;
    x = static_cast<float>(tx);
    y = static_cast<float>(ty);
    z = static_cast<float>(tz);
    return std::isfinite(x) && std::isfinite(y) && std::isfinite(z);
}

} // namespace

bool make_test_abc(const char* abc_path, std::string& err) {
    try {
        AbcG::OArchive archive(AbcC::WriteArchive(), abc_path);
        AbcG::OXform parent(archive.getTop(), "parent");
        AbcG::OXform inherited(parent, "inherited");
        AbcG::OPoints points(inherited, "pts");
        AbcG::OXform detached(parent, "detached");
        AbcG::OPoints detached_points(detached, "pts");

        // 2 帧 × 3 点（确定性：帧 1 沿 +y 平移 1）
        const float frame0[9] = { 0.f, 0.f, 0.f, 1.f, 0.f, 0.f, 0.f, 0.f, 2.f };
        // Reordered IDs at the second sample verify canonical point order. The
        // parent translation changes between samples; the inherited child has
        // an affine x-scale/translation, while detached disables inheritance.
        const float frame1[9] = { 0.f, 1.f, 2.f, 1.f, 1.f, 0.f, 0.f, 1.f, 0.f };
        const uint64_t ids[3] = { 0, 1, 2 };
        const uint64_t ids_reordered[3] = { 2, 1, 0 };
        const std::vector<Alembic::AbcCoreAbstract::chrono_t> sample_times{0.0, 2.0 / 24.0};
        const Alembic::AbcCoreAbstract::TimeSampling sampling(
            Alembic::AbcCoreAbstract::TimeSamplingType(Alembic::AbcCoreAbstract::TimeSamplingType::kAcyclic),
            sample_times);
        const auto sampling_id = archive.addTimeSampling(sampling);
        parent.getSchema().setTimeSampling(sampling_id);
        points.getSchema().setTimeSampling(sampling_id);
        detached_points.getSchema().setTimeSampling(sampling_id);

        Imath::M44d parent0; parent0.makeIdentity(); parent0[3][0] = 10.0;
        Imath::M44d parent1; parent1.makeIdentity(); parent1[3][0] = 20.0;
        Imath::M44d inherited_matrix; inherited_matrix.makeIdentity();
        inherited_matrix[0][0] = 2.0;
        inherited_matrix[3][1] = 1.0;
        Imath::M44d detached_matrix; detached_matrix.makeIdentity();
        detached_matrix[3][2] = 3.0;
        for (int f = 0; f < 2; ++f) {
            AbcG::XformSample parent_sample;
            parent_sample.setMatrix(f == 0 ? parent0 : parent1);
            parent.getSchema().set(parent_sample);
        }
        AbcG::XformSample inherited_sample;
        inherited_sample.setMatrix(inherited_matrix);
        inherited_sample.setInheritsXforms(true);
        inherited.getSchema().set(inherited_sample);
        AbcG::XformSample detached_sample;
        detached_sample.setMatrix(detached_matrix);
        detached_sample.setInheritsXforms(false);
        detached.getSchema().set(detached_sample);

        for (int f = 0; f < 2; ++f) {
            const float* pts = f == 0 ? frame0 : frame1;
            AbcG::P3fArraySample pos_sample(reinterpret_cast<const Imath::V3f*>(pts), 3);
            AbcG::UInt64ArraySample id_sample(f == 0 ? ids : ids_reordered, 3);
            AbcG::OPointsSchema::Sample sample(pos_sample, id_sample);
            points.getSchema().set(sample);
            detached_points.getSchema().set(sample);
        }
        return true;
    } catch (std::exception& e) {
        err = e.what();
        return false;
    }
}

bool alembic_to_pcache(const char* abc_path, const char* object_path, float fps,
                       const char* out_pcache, std::string& err) {
    if (!abc_path || !abc_path[0] || !out_pcache || !out_pcache[0] || !std::isfinite(fps) || fps <= 0.f) {
        err = "invalid Alembic input, output, or fps";
        return false;
    }
    try {
        AbcG::IArchive archive(AbcC::ReadArchive(), abc_path);
        if (!archive.valid()) {
            err = "cannot open archive";
            return false;
        }

        // 遍历归档：优先 IPoints，退化首个 IPolyMesh
        struct ObjectPath { AbcG::IObject object; std::string path; std::vector<AbcG::IXform> xforms; };
        struct Candidate { AbcG::IObject object; std::string path; bool points; std::vector<AbcG::IXform> xforms; };
        std::vector<Candidate> points_list;
        std::vector<Candidate> mesh_list;
        std::vector<ObjectPath> stack{ { archive.getTop(), "", {} } };
        while (!stack.empty()) {
            ObjectPath current = std::move(stack.back());
            stack.pop_back();
            AbcG::IObject obj = current.object;
            for (size_t i = 0; i < obj.getNumChildren(); ++i) {
                const AbcG::ObjectHeader& header = obj.getChildHeader(i);
                const std::string child_path = current.path + "/" + header.getName();
                std::vector<AbcG::IXform> child_xforms = current.xforms;
                AbcG::IObject child = obj.getChild(i);
                if (AbcG::IXform::matches(header))
                    child_xforms.emplace_back(child, AbcG::kWrapExisting);
                if (AbcG::IPoints::matches(header)) {
                    points_list.push_back({ child, child_path, true, current.xforms });
                    continue;
                }
                if (AbcG::IPolyMesh::matches(header)) {
                    mesh_list.push_back({ child, child_path, false, current.xforms });
                }
                stack.push_back({ std::move(child), child_path, std::move(child_xforms) });
            }
        }

        const bool has_requested_object = object_path && object_path[0];
        Candidate selected;
        bool found = false;
        const std::string requested = has_requested_object && object_path[0] == '/'
                                          ? object_path : (has_requested_object ? std::string("/") + object_path : "");
        const auto choose = [&](const std::vector<Candidate>& candidates) {
            for (const Candidate& candidate : candidates) {
                if (!has_requested_object || candidate.path == requested) {
                    selected = candidate;
                    return true;
                }
            }
            return false;
        };
        if (has_requested_object) found = choose(points_list) || choose(mesh_list);
        else found = choose(points_list) || choose(mesh_list);
        if (!found) {
            err = has_requested_object ? "requested Points/PolyMesh object path not found"
                                       : "no Points/PolyMesh objects in archive";
            return false;
        }
        std::vector<u32> frame_ids;
        std::vector<float> data;
        u32 point_count = 0;
        std::vector<int32_t> reference_face_counts;
        std::vector<int32_t> reference_face_indices;
        std::vector<uint64_t> canonical_ids;
        std::unordered_map<uint64_t, size_t> canonical_id_to_index;
        std::string sample_error;
        const auto extract = [&](auto& schema) {
            const size_t samples = schema.getNumSamples();
            if (samples == 0 || samples > std::numeric_limits<u32>::max()) return false;
            const auto time_sampling = schema.getTimeSampling();
            if (!time_sampling) return false;
            for (size_t s = 0; s < samples; ++s) {
                AbcG::ISampleSelector sel(static_cast<AbcG::index_t>(s));
                AbcG::P3fArraySamplePtr pos = schema.getPositionsProperty().getValue(sel);
                if (!pos) return false;
                const double frame_value = static_cast<double>(time_sampling->getSampleTime(static_cast<AbcG::index_t>(s))) * fps;
                if (!std::isfinite(frame_value) || frame_value < 0.0 ||
                    frame_value > static_cast<double>(std::numeric_limits<u32>::max())) return false;
                const long long rounded_frame = std::llround(frame_value);
                if (rounded_frame < 0 || rounded_frame > std::numeric_limits<u32>::max() ||
                    (!frame_ids.empty() && static_cast<u32>(rounded_frame) <= frame_ids.back())) return false;
                Imath::M44d world_transform;
                if (!sample_world_transform(selected.xforms,
                        static_cast<double>(time_sampling->getSampleTime(static_cast<AbcG::index_t>(s))),
                        world_transform)) {
                    sample_error = "Alembic IXform chain contains an invalid or non-affine sample";
                    return false;
                }
                if constexpr (std::is_same_v<std::decay_t<decltype(schema)>, AbcG::IPolyMeshSchema>) {
                    const auto face_counts = schema.getFaceCountsProperty().getValue(sel);
                    const auto face_indices = schema.getFaceIndicesProperty().getValue(sel);
                    if (!face_counts || !face_indices) return false;
                    const std::vector<int32_t> current_counts(face_counts->get(), face_counts->get() + face_counts->size());
                    const std::vector<int32_t> current_indices(face_indices->get(), face_indices->get() + face_indices->size());
                    if (s == 0) {
                        reference_face_counts = current_counts;
                        reference_face_indices = current_indices;
                    } else if (current_counts != reference_face_counts || current_indices != reference_face_indices) {
                        return false;
                    }
                }
                const size_t count = pos->size();
                if (point_count == 0) point_count = (u32)count;
                if (count == 0 || count != point_count || count > std::numeric_limits<u32>::max()) return false;
                const Imath::V3f* p = pos->get();
                std::vector<size_t> output_index(count);
                if constexpr (std::is_same_v<std::decay_t<decltype(schema)>, AbcG::IPointsSchema>) {
                    const auto id_sample = schema.getIdsProperty().getValue(sel);
                    if (!id_sample || id_sample->size() != count) return false;
                    const uint64_t* ids = id_sample->get();
                    std::unordered_set<uint64_t> sample_ids;
                    sample_ids.reserve(count);
                    if (s == 0) {
                        canonical_ids.assign(ids, ids + count);
                        canonical_id_to_index.reserve(count);
                        for (size_t i = 0; i < count; ++i) {
                            if (!canonical_id_to_index.emplace(ids[i], i).second) return false;
                        }
                    }
                    for (size_t i = 0; i < count; ++i) {
                        if (!sample_ids.insert(ids[i]).second) return false;
                        const auto found_id = canonical_id_to_index.find(ids[i]);
                        if (found_id == canonical_id_to_index.end()) return false;
                        output_index[i] = found_id->second;
                    }
                    if (sample_ids.size() != canonical_ids.size()) return false;
                } else {
                    for (size_t i = 0; i < count; ++i) output_index[i] = i;
                }
                const size_t frame_offset = data.size();
                if (count > (std::numeric_limits<size_t>::max() - frame_offset) / 3) return false;
                data.resize(frame_offset + count * 3);
                for (size_t i = 0; i < count; ++i) {
                    const size_t dst = frame_offset + output_index[i] * 3;
                    if (!transform_point(p[i], world_transform, data[dst], data[dst + 1], data[dst + 2])) {
                        sample_error = "Alembic point or transformed world position is non-finite/out of range";
                        return false;
                    }
                }
                frame_ids.push_back(static_cast<u32>(rounded_frame));
            }
            return true;
        };
        bool extracted = false;
        if (selected.points) {
            AbcG::IPoints points(selected.object, AbcG::kWrapExisting);
            extracted = extract(points.getSchema());
        } else {
            AbcG::IPolyMesh mesh(selected.object, AbcG::kWrapExisting);
            extracted = extract(mesh.getSchema());
        }

        if (!extracted || point_count == 0 || frame_ids.empty()) {
            err = sample_error.empty()
                ? "Alembic samples are empty, non-finite, or have changing topology"
                : sample_error;
            return false;
        }
        return write_pcache_file(out_pcache, point_count, frame_ids, data, err);
    } catch (std::exception& e) {
        err = e.what();
        return false;
    }
}

int verify_pcache(const char* pcache_path, std::string& err) {
    if (!pcache_path || !pcache_path[0]) { err = "empty pcache path"; return -1; }
    FILE* f = std::fopen(pcache_path, "rb");
    if (!f) {
        err = "cannot open pcache";
        return -1;
    }
    char magic[4] = {};
    u32 frame_count = 0, point_count = 0;
    bool ok = std::fread(magic, 1, 4, f) == 4 && std::memcmp(magic, "PCH1", 4) == 0 &&
              std::fread(&frame_count, sizeof(u32), 1, f) == 1 &&
              std::fread(&point_count, sizeof(u32), 1, f) == 1;
    if (!ok || frame_count == 0 || frame_count > (u32)std::numeric_limits<int>::max() || point_count == 0) {
        std::fclose(f); err = "bad/truncated pcache"; return -1;
    }
    const std::uint64_t frame_bytes = std::uint64_t(frame_count) * sizeof(u32);
    constexpr std::uint64_t header_bytes = 3 * sizeof(u32);
    constexpr std::uint64_t floats_per_point_frame = 3;
    constexpr std::uint64_t bytes_per_float = sizeof(float);
    const std::uint64_t fixed_bytes = header_bytes + frame_bytes;
    const std::uint64_t frame_point_scale = std::uint64_t(frame_count) *
                                            floats_per_point_frame * bytes_per_float;
    if (frame_point_scale == 0 || point_count >
        (std::numeric_limits<std::uint64_t>::max() - fixed_bytes) / frame_point_scale) {
        std::fclose(f); err = "pcache dimensions overflow"; return -1;
    }
    const std::uint64_t expected_bytes = fixed_bytes +
        std::uint64_t(point_count) * frame_point_scale;
#ifdef _WIN32
    const bool size_ok = _fseeki64(f, 0, SEEK_END) == 0;
    const __int64 signed_size = size_ok ? _ftelli64(f) : -1;
    const bool rewind_ok = _fseeki64(f, 12, SEEK_SET) == 0;
#else
    const bool size_ok = fseeko(f, 0, SEEK_END) == 0;
    const off_t signed_size = size_ok ? ftello(f) : off_t(-1);
    const bool rewind_ok = fseeko(f, 12, SEEK_SET) == 0;
#endif
    if (!size_ok || signed_size < 0 || !rewind_ok) {
        std::fclose(f); err = "cannot determine pcache length"; return -1;
    }
    if (static_cast<std::uint64_t>(signed_size) != expected_bytes) {
        std::fclose(f); err = static_cast<std::uint64_t>(signed_size) < expected_bytes
            ? "truncated pcache" : "pcache has trailing bytes"; return -1;
    }
    u32 previous_frame = 0;
    for (u32 index = 0; index < frame_count; ++index) {
        u32 frame = 0;
        if (std::fread(&frame, sizeof(frame), 1, f) != 1) {
            std::fclose(f); err = "truncated pcache frame IDs"; return -1;
        }
        if (index > 0 && frame <= previous_frame) {
            std::fclose(f); err = "pcache frame IDs are not increasing"; return -1;
        }
        previous_frame = frame;
    }
    float chunk[4096];
    const std::uint64_t value_count = std::uint64_t(point_count) * frame_count * 3;
    std::uint64_t remaining = value_count;
    while (remaining > 0) {
        const size_t count = static_cast<size_t>(std::min<std::uint64_t>(remaining, std::size(chunk)));
        if (std::fread(chunk, sizeof(float), count, f) != count) {
            std::fclose(f); err = "truncated pcache positions"; return -1;
        }
        for (size_t i = 0; i < count; ++i) {
            if (!std::isfinite(chunk[i])) {
                std::fclose(f); err = "pcache contains non-finite position"; return -1;
            }
        }
        remaining -= count;
    }
    std::fclose(f);
    err.clear();
    return (int)frame_count;
}

} // namespace pfx_convert
