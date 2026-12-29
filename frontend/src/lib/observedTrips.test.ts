import assert from 'node:assert/strict';
import { test } from 'node:test';
import { observedTrips } from './observedTrips.ts';

test('observedTrips : flux des passages, sinon courses suivies par GPS', () => {
  const stat = (trip_count: number, estimated_trip_count: number, arrival_estimated_trip_count: number) => (
    { trip_count, estimated_trip_count, arrival_estimated_trip_count });
  assert.equal(observedTrips(stat(4, 2, 3)), 4);
  // 217 : absente du flux, une arrivée mesurée sans départ connu.
  assert.equal(observedTrips(stat(0, 1, 2)), 2);
  assert.equal(observedTrips(stat(0, 0, 0)), 0);
});
