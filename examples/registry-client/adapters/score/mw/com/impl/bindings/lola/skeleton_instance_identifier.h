// Research adapter: preserves key equality for one fixed service identifier.
// This replaces upstream ID/logging dependencies, not synchronization logic.
#pragma once
#include <cstddef>
#include <cstdint>
#include <functional>
namespace score::mw::com::impl::lola {
struct SkeletonInstanceIdentifier {
    std::uint16_t service_id;
    std::uint16_t instance_id;
};
inline bool operator==(const SkeletonInstanceIdentifier& a,
                       const SkeletonInstanceIdentifier& b) noexcept {
    return a.service_id == b.service_id && a.instance_id == b.instance_id;
}
}
namespace std {
template <> struct hash<score::mw::com::impl::lola::SkeletonInstanceIdentifier> {
    std::size_t operator()(const score::mw::com::impl::lola::SkeletonInstanceIdentifier& id) const noexcept {
        return (static_cast<std::size_t>(id.service_id) << 16U) | id.instance_id;
    }
};
}
