#include "DawnPlayWorld.h"
#include "Engine/Graphics/Utilities/GeometryFirstHit.h"
#include "Engine/Graphics/RHI/Core/RHIMath.h"

#include <algorithm>
#include <cmath>

namespace primal::tests::dawn_sponza {
namespace {
using math::v3;
using graphics::rhi::math::Cross;
using graphics::rhi::math::Dot;
using graphics::ray_geometry::MeshBLAS;
using graphics::ray_geometry::Triangle;

constexpr float kStep = 1.f / 120.f;
constexpr float kGravity = 9.81f;
constexpr float kSkin = .0001f;
constexpr float kWalkSpeed = 2.4f;     // PlayRobotAnimation.WalkSpeed
constexpr float kJumpSpeed = 4.4f;     // PhysicsWorld::character_step
constexpr float kSpan = DawnPlayWorld::kHeight - 2 * DawnPlayWorld::kRadius;

v3 Up(float y) { return {0, y, 0}; }
v3 Forward(float yaw) { return {std::sin(yaw), 0, std::cos(yaw)}; }
v3 Right(float yaw) { return {-std::cos(yaw), 0, std::sin(yaw)}; }
v3 XYZ(const float* p) { return {p[0], p[1], p[2]}; }
float LengthSquared(v3 p) { return Dot(p, p); }

// Separation vector from the triangle to a vertical segment. The minimum is
// either an endpoint projected on the face, or a closest pair on an edge.
// For an interior pair on the vertical segment only the XZ distance matters.
v3 Separation(const Triangle& t, v3 bottom, float span) {
    const v3 a = XYZ(t.a), b = a + XYZ(t.e1), c = a + XYZ(t.e2);
    const v3 n = Cross(b - a, c - a);
    const float n2 = LengthSquared(n);
    v3 best = bottom - a;
    auto take = [&](v3 v) {
        if (LengthSquared(v) < LengthSquared(best)) best = v;
    };
    auto face = [&](v3 p) {
        if (n2 > 1.e-16f && Dot(Cross(b - a, p - a), n) >= 0 &&
            Dot(Cross(c - b, p - b), n) >= 0 && Dot(Cross(a - c, p - c), n) >= 0)
            take(n * (Dot(p - a, n) / n2));
    };
    face(bottom);
    if (span > 0) face(bottom + Up(span));
    auto edge = [&](v3 start, v3 end) {
        const v3 d = end - start, v = bottom - start;
        const float d2 = LengthSquared(d);
        if (d2 == 0) return;
        auto endpoint = [&](v3 q) { take(q - d * std::clamp(Dot(q, d) / d2, 0.f, 1.f)); };
        endpoint(v);
        if (span == 0) return;
        endpoint(v + Up(span));
        const float horizontal = d.x * d.x + d.z * d.z;
        const float u = horizontal > 0 ? std::clamp((v.x * d.x + v.z * d.z) / horizontal, 0.f, 1.f) : 0.f;
        const v3 q = v - d * u;
        take(q + Up(std::clamp(-q.y, 0.f, span)));
    };
    edge(a, b);
    edge(b, c);
    edge(c, a);
    return best;
}
}

void DawnPlayWorld::AddMesh(std::shared_ptr<const MeshBLAS> mesh) {
    meshes_.push_back(std::move(mesh));
}

bool DawnPlayWorld::Start(u32 seed) {
    // The outer walls have gaps facing the gallery. Use the actual ground
    // slab's footprint as a final guard, not the much larger exterior roof.
    float area = 0;
    for (const auto& mesh : meshes_) {
        if (!mesh || mesh->nodes.empty() || mesh->triangles.empty()) return false;
        const auto& root = mesh->nodes[0];
        const v3 lo = XYZ(root.lo), hi = XYZ(root.hi);
        if (lo.x > -kRadius || hi.x < kRadius || lo.z > -kRadius || hi.z < kRadius ||
            hi.y - lo.y > .001f || lo.y < -.75f || hi.y > .35f) continue;
        const float footprint = (hi.x - lo.x) * (hi.z - lo.z);
        if (footprint <= area) continue;
        const float floor = (lo.y + hi.y) * .5f;
        for (const auto& triangle : mesh->triangles) {
            if (LengthSquared(Separation(triangle, Up(floor), 0)) > 1.e-8f) continue;
            floorMin_ = {lo.x, floor, lo.z};
            floorMax_ = {hi.x, floor, hi.z};
            area = footprint;
            break;
        }
    }
    if (area == 0) return false;
    state_ = {};
    state_.feet = Up(floorMin_.y);
    aimPitch_ = state_.pitch;
    random_ = seed ? seed : 0xba5eba11u;
    accumulator_ = verticalSpeed_ = 0;
    clearedPlayer_.fill(false);
    AimCamera();
    return true;
}

DawnPlayWorld::Hit DawnPlayWorld::Sweep(v3 bottom, float span, float radius, v3 delta) const {
    Hit hit{};
    if (LengthSquared(delta) < 1.e-16f) return hit;
    auto plane = [&](float gap, v3 normal) {
        const float closing = -Dot(delta, normal);
        if (closing > 0 && gap < closing * hit.fraction)
            hit = {std::max(0.f, gap / closing), normal};
    };
    plane(bottom.y - radius - floorMin_.y, Up(1));
    plane(bottom.x - radius - floorMin_.x, v3{1, 0, 0});
    plane(floorMax_.x - bottom.x - radius, v3{-1, 0, 0});
    plane(bottom.z - radius - floorMin_.z, v3{0, 0, 1});
    plane(floorMax_.z - bottom.z - radius, v3{0, 0, -1});

    v3 lo{}, hi{};
    for (int i = 0; i < 3; ++i) {
        lo[i] = bottom[i] + std::min(0.f, delta[i]) - radius - kSkin;
        hi[i] = bottom[i] + std::max(0.f, delta[i]) + radius + kSkin;
    }
    hi.y += span;
    for (const auto& mesh : meshes_) {
        // BuildMeshBLAS rejects depth >=63. No per-step allocation or CPU
        // copy of the renderer's triangle set.
        u32 pending[64], size = 1;
        pending[0] = 0;
        while (size) {
            const auto& node = mesh->nodes[pending[--size]];
            if (node.lo[0] > hi.x || node.lo[1] > hi.y || node.lo[2] > hi.z ||
                node.hi[0] < lo.x || node.hi[1] < lo.y || node.hi[2] < lo.z) continue;
            if (!node.links[3]) {
                pending[size++] = node.links[0];
                pending[size++] = node.links[1];
                continue;
            }
            for (u32 i = 0; i < node.links[3]; ++i) {
                const auto& triangle = mesh->triangles[node.links[2] + i];
                // Conservative advancement against the current separating
                // plane. Test both faces, edges and corners even on thin walls.
                float t = 0;
                for (int iter = 0; iter < 12 && t < hit.fraction; ++iter) {
                    const v3 separation = Separation(triangle, bottom + delta * t, span);
                    const float distance = std::sqrt(LengthSquared(separation));
                    if (distance < 1.e-7f) break;
                    const v3 normal = separation / distance;
                    const float closing = -Dot(delta, normal);
                    if (closing <= 1.e-7f) break;
                    if (distance <= radius + kSkin) {
                        hit = {t, normal};
                        break;
                    }
                    t += (distance - radius) / closing;
                }
            }
        }
    }
    return hit;
}

bool DawnPlayWorld::Move(v3& bottom, float span, float radius, v3& velocity) const {
    float remaining = kStep;
    bool grounded = false;
    for (int i = 0; i < 5; ++i) {
        const v3 delta = velocity * remaining;
        const Hit hit = Sweep(bottom, span, radius, delta);
        bottom += delta * hit.fraction;
        if (hit.fraction >= 1) break;
        remaining *= 1 - hit.fraction;
        const float incoming = Dot(velocity, hit.normal);
        const bool sphere = span == 0;
        const float restitution = sphere && incoming < -.65f ? .56f : 0.f;
        velocity -= hit.normal * ((1 + restitution) * incoming);
        if (hit.normal.y > .65f) {
            grounded = true;
            if (sphere) {
                const float damping = restitution > 0 ? .8f : .975f;
                velocity.x *= damping;
                velocity.z *= damping;
            }
        }
    }
    return grounded;
}

void DawnPlayWorld::AimCamera() {
    auto& s = state_;
    const v3 pivot = s.feet + Up(1.22f);
    const v3 view = Forward(s.yaw) * std::cos(aimPitch_) + Up(std::sin(aimPitch_));
    const v3 arm = Right(s.yaw) * .52f - view * 2.9f;
    // Sweep the whole boom including the shoulder offset. The near-plane
    // corners remain in front of the obstruction when the boom retracts.
    const float fraction = Sweep(pivot, 0, .2f, arm).fraction;
    v3 offset = arm * fraction;
    s.pitch = aimPitch_;
    if (fraction < .7f) {
        // Lift the eye above the head when backing against a wall, where a
        // purely retracted camera would end up inside the robot. Keep the
        // user's aim independent of this temporary change in view angle.
        const v3 lift = Up(3.4f * (.7f - fraction));
        offset += lift * Sweep(pivot + offset, 0, .2f, lift).fraction;
        offset = offset * Sweep(pivot, 0, .2f, offset).fraction;
        s.pitch = std::atan2(-offset.y, -Dot(offset, Forward(s.yaw)));
    }
    s.camera = pivot + offset;
}

void DawnPlayWorld::Throw() {
    auto& s = state_;
    if (s.orbCount == kMaxOrbs) return;
    auto& orb = s.orbs[s.orbCount++];
    s.mana = 100 - s.orbCount * (100 / kMaxOrbs);
    s.facing = s.yaw;
    // Sweep from inside the player's capsule to the launch socket. Spawning
    // unconditionally at arm's length would place an orb behind a nearby wall.
    const v3 shoulder = s.feet + Up(1.28f) + Right(s.yaw) * .2f;
    const v3 reach = Forward(s.yaw) * .58f;
    orb.position = shoulder + reach * Sweep(shoulder, 0, kOrbRadius, reach).fraction;
    const float angle = std::clamp(aimPitch_ + .45f, -.55f, .95f);
    orb.velocity = (Forward(s.yaw) * std::cos(angle) + Up(std::sin(angle))) * 8.f;

    random_ ^= random_ << 13;
    random_ ^= random_ >> 17;
    random_ ^= random_ << 5;
    const float hue = float(random_ & 0xffffffu) * (6.f / 16777216.f);
    for (int i = 0; i < 3; ++i) {
        const float d = std::abs(hue - 2 * i);
        orb.color[i] = .05f + .95f * std::clamp(2.f - std::min(d, 6.f - d), 0.f, 1.f);
    }
}

void DawnPlayWorld::SolveOrbContacts(v3 playerVelocity, const ClothContact& cloth) {
    auto& s = state_;
    auto push = [&](Orb& orb, v3 correction) {
        const Hit hit = Sweep(orb.position, 0, kOrbRadius, correction);
        orb.position += correction * hit.fraction;
        return hit;
    };
    const v3 bottom = s.feet + Up(kRadius);
    for (int i = 0; i < s.orbCount; ++i) {
        Orb& a = s.orbs[i];
        if (cloth) {
            v3 position = a.position, velocity = a.velocity;
            if (cloth(position, velocity, kOrbRadius)) {
                // A displaced curtain can squeeze a sphere against a pillar
                // or floor. Sweep the separation too, then reject inward speed.
                const Hit hit = push(a, position - a.position);
                a.velocity = velocity - hit.normal * std::min(0.f, Dot(velocity, hit.normal));
            }
        }
        const v3 axis = bottom + Up(std::clamp(a.position.y - bottom.y, 0.f, kSpan));
        const v3 away = a.position - axis;
        const float distance = std::sqrt(LengthSquared(away));
        if (distance >= kRadius + kOrbRadius) {
            clearedPlayer_[i] = true;
        } else if (clearedPlayer_[i] && distance > .00001f) {
            const v3 n = away / distance;
            push(a, n * (kRadius + kOrbRadius - distance));
            a.velocity -= n * (1.35f * std::min(0.f, Dot(a.velocity - playerVelocity, n)));
        }
        for (int j = 0; j < i; ++j) {
            Orb& b = s.orbs[j];
            const v3 separation = a.position - b.position;
            if (LengthSquared(separation) >= 4 * kOrbRadius * kOrbRadius) continue;
            const float d = std::sqrt(LengthSquared(separation));
            const v3 n = d > .00001f ? separation / d : Right(s.yaw);
            const v3 correction = n * (kOrbRadius - d * .5f);
            push(a, correction);
            push(b, -correction);
            const float impulse = -.8f * std::min(0.f, Dot(a.velocity - b.velocity, n));
            a.velocity += n * impulse;
            b.velocity -= n * impulse;
        }
    }
}

void DawnPlayWorld::Step(v3 intent, const ClothContact& cloth) {
    auto& s = state_;
    const v3 before = s.feet;
    v3 bottom = before + Up(kRadius);
    v3 velocity = intent * kWalkSpeed + Up(verticalSpeed_ - kGravity * kStep);
    s.grounded = Move(bottom, kSpan, kRadius, velocity);
    s.feet = bottom - Up(kRadius);
    verticalSpeed_ = s.grounded ? 0 : velocity.y;
    const v3 actual = (s.feet - before) / kStep;
    s.speed = std::hypot(actual.x, actual.z);
    for (int i = 0; i < s.orbCount; ++i) {
        auto& orb = s.orbs[i];
        orb.velocity.y -= kGravity * kStep;
        Move(orb.position, 0, kOrbRadius, orb.velocity);
    }
    SolveOrbContacts(actual, cloth);
}

void DawnPlayWorld::Update(float seconds, const Input& input, const ClothContact& cloth) {
    auto& s = state_;
    s.yaw = std::remainder(s.yaw + input.yawDelta, math::two_pi);
    aimPitch_ = std::clamp(aimPitch_ + input.pitchDelta, -.9f, .4f);
    v3 intent = Forward(s.yaw) * input.forward + Right(s.yaw) * input.right;
    const float speed = std::sqrt(LengthSquared(intent));
    if (speed > 0) {
        intent /= speed;
        s.facing = std::atan2(intent.x, intent.z);
    }
    if (input.light) s.lamp = (s.lamp + 1) % 3;
    if (input.throwOrb) Throw();
    if (input.jump && s.grounded) {
        verticalSpeed_ = kJumpSpeed;
        s.grounded = false;
    }
    // Avoid replaying an entire background-tab pause on the first visible frame.
    accumulator_ += std::clamp(seconds, 0.f, .1f);
    while (accumulator_ >= kStep) {
        Step(intent, cloth);
        accumulator_ -= kStep;
    }
    AimCamera();
}
}
