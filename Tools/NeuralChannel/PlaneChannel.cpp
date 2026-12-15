#include "PlaneChannel.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <locale>
#include <sstream>

namespace primal::neural::channel {
namespace {

bool ReadLine(std::istream& stream, std::string& line) {
    if (!std::getline(stream, line)) return false;
    if (!line.empty() && line.back() == '\r') line.pop_back();
    return true;
}

template<std::size_t N>
bool ReadNumbers(std::istream& stream, std::array<double, N>& result) {
    std::string line;
    if (!ReadLine(stream, line)) return false;
    std::istringstream values(line);
    values.imbue(std::locale::classic());
    for (std::size_t i = 0; i < N; ++i) {
        if (i > 0 && values.get() != ',') return false;
        if (!(values >> result[i]) || !std::isfinite(result[i])) return false;
        values >> std::ws;
    }
    return values.eof();
}

bool Contains(const Point& point) {
    return 0 <= point.x && point.x <= kChannel.length && 0 <= point.y && point.y <= kChannel.height;
}

} // namespace

ModelSignature Signature() {
    return {{"xy", "channel.xy.normalized.v1", 2},
            {"uvp", "channel.velocity-pressure.normalized.v1", 3}};
}

Status MakeFeatures(const Case& physicalCase, std::span<const Point> points,
                    std::vector<float>& out) {
    if (physicalCase != kChannel || points.empty() || points.size() > kMaxBatchRows) {
        return {Error::OutOfRange, "expected the fixed SI channel case and 1–4096 points"};
    }
    if (!std::all_of(points.begin(), points.end(), Contains)) {
        return {Error::OutOfRange, "point is outside the channel in SI coordinates"};
    }
    out.resize(2 * points.size());
    for (std::size_t i = 0; i < points.size(); ++i) {
        out[2 * i] = static_cast<float>(points[i].x / kChannel.length);
        out[2 * i + 1] = static_cast<float>(points[i].y / kChannel.height);
    }
    return {};
}

Status CheckReferenceField(std::istream& field, ReferenceMetrics& out) {
    constexpr int intervals = 64;
    constexpr double coordinateTolerance = 1e-10; // absolute metres
    std::string header;
    std::array<double, 6> parameters{};
    if (!ReadLine(field, header) ||
        header != "plane-channel-steady-v1,H_m,L_m,mu_Pa_s,deltaP_Pa,rho_kg_m3,outletGauge_Pa" ||
        !ReadNumbers(field, parameters)) {
        return {Error::SchemaMismatch, "expected plane-channel-steady-v1 case in SI units"};
    }
    if (Case{parameters[0], parameters[1], parameters[2], parameters[3], parameters[4], parameters[5]}
        != kChannel) {
        return {Error::OutOfRange, "reference parameters do not match the fixed channel case"};
    }
    if (!ReadLine(field, header) || header != "x_m,y_m,u_m_s,v_m_s,p_Pa") {
        return {Error::SchemaMismatch, "expected x/y in metres, velocity in m/s and pressure in Pa"};
    }

    ReferenceMetrics metrics;
    for (const double section : {0.0, 0.5, 1.0}) {
        double integral = 0;
        for (int row = 0; row <= intervals; ++row) {
            std::array<double, 5> values{};
            if (!ReadNumbers(field, values)) {
                return {Error::SchemaMismatch, "incomplete or malformed channel section"};
            }
            const auto [x, y, u, v, p] = values;
            const double eta = static_cast<double>(row) / intervals;
            if (std::abs(x - section * kChannel.length) > coordinateTolerance ||
                std::abs(y - eta * kChannel.height) > coordinateTolerance) {
                return {Error::OutOfRange, "channel sample position or axis order is incorrect"};
            }
            const double expectedU = 4 * kCenterSpeed * eta * (1 - eta);
            const double expectedP = kChannel.pressureDrop * (1 - section) + kChannel.outletPressure;
            metrics.maxVelocityError = std::max(metrics.maxVelocityError, std::hypot(u - expectedU, v));
            metrics.maxPressureError = std::max(metrics.maxPressureError, std::abs(p - expectedP));
            integral += (row == 0 || row == intervals ? 0.5 : 1.) * u;
            ++metrics.samples;
        }
        const double q = integral * kChannel.height / intervals;
        metrics.maxFlowRelativeError =
            std::max(metrics.maxFlowRelativeError, std::abs(q / kFlowPerWidth - 1));
    }
    field >> std::ws;
    if (field.peek() != std::char_traits<char>::eof()) {
        return {Error::SchemaMismatch, "unexpected extra rows at end of channel field"};
    }
    out = metrics;
    // Point values are analytic fixtures. The flow includes quadrature error.
    if (metrics.maxVelocityError > 1e-6 * kCenterSpeed ||
        metrics.maxPressureError > 1e-6 * kChannel.pressureDrop ||
        metrics.maxFlowRelativeError > 0.001) {
        return {Error::OutOfRange, "reference profile, gauge pressure or section flow is out of tolerance"};
    }
    return {};
}

} // namespace primal::neural::channel
