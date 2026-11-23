'use strict';
// Evidence has already passed the Python oracle. Keep uint64 comparisons exact
// after web_safe() encodes values above JavaScript's safe integer range.
const recoverySemantics = Object.freeze({
  boundaryFor(sample, observations) {
    const boundaries = observations.publisher_boundaries || [observations.publisher_boundary];
    return boundaries.find(boundary => String(boundary.gateway_session ?? 1) === String(sample.gateway_session ?? 1));
  },
  classify(sample, boundary) {
    if (String(sample.gateway_session ?? 1) !== String(boundary.gateway_session ?? 1)) return 'wrong_session';
    if (String(sample.source_instance) !== String(boundary.source_instance)) return 'wrong_source';
    return BigInt(sample.sequence) > BigInt(boundary.sequence) ? 'fresh' : 'historical';
  },
  isFresh(sample, boundary) {
    return this.classify(sample, boundary) === 'fresh';
  }
});
if (typeof module !== 'undefined') module.exports = recoverySemantics;
