#include "PlaneChannel.h"

#include <filesystem>
#include <fstream>
#include <iostream>

int main(int argc, char** argv) {
    if (argc != 3 || std::string_view(argv[1]) != "check-field") {
        std::cerr << "Usage: neural-channel check-field <reference.csv>\n";
        return 2;
    }
    std::ifstream field{std::filesystem::path(argv[2])};
    if (!field) {
        std::cerr << "Cannot open reference field\n";
        return 2;
    }
    primal::neural::channel::ReferenceMetrics metrics;
    const auto status = primal::neural::channel::CheckReferenceField(field, metrics);
    if (!status) {
        std::cerr << status.reason << '\n';
        return 1;
    }
    std::cout << "samples=" << metrics.samples
              << " velocity_max_m_s=" << metrics.maxVelocityError
              << " pressure_max_Pa=" << metrics.maxPressureError
              << " flow_relative_error=" << metrics.maxFlowRelativeError << '\n';
    return 0;
}
