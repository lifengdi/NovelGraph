import { describe, expect, it } from 'vitest'
import { centroid, pointXY, reached, stopChapters } from './mapModel'

describe('mapModel', () => {
  it('pointXY 接受 [x,y] 和 [[x,y]]', () => {
    expect(pointXY({ coords: [3, 4] })).toEqual([3, 4])
    expect(pointXY({ coords: [[5, 6]] })).toEqual([5, 6])
    expect(pointXY({ coords: [] })).toBeNull()
  })
  it('stopChapters 优先用 style.stops，否则按区间均分', () => {
    const coords = [[0, 0], [1, 1], [2, 2]]
    expect(stopChapters({ coords, style: { stops: [3, 8, 20] }, chapters: null })).toEqual([3, 8, 20])
    expect(stopChapters({ coords, style: {}, chapters: [10, 21] })).toEqual([10, 15, 20])
    expect(stopChapters({ coords: [[0, 0]], style: null, chapters: [7, 8] })).toEqual([7])
  })
  it('reached 按章节回放', () => {
    const f = { coords: [[0, 0], [1, 1], [2, 2]], style: { stops: [3, 8, 20] }, chapters: null }
    expect(reached(f, 2)).toEqual([])
    expect(reached(f, 8)).toEqual([[0, 0], [1, 1]])
    expect(reached(f, 999)).toHaveLength(3)
  })
  it('centroid', () => {
    expect(centroid([[0, 0], [10, 0], [10, 10], [0, 10]])).toEqual([5, 5])
  })
})
