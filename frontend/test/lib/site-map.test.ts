import { afterEach, describe, expect, it, vi } from 'vitest'

import { BAG3D_MAX_PARTS, fetchBuildingShapes, placesFrom, searchPlaces } from '@/lib/api/site-map'

const respond = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }))
const mockFetch = (impl: (url: string, init?: RequestInit) => Promise<Response>) => {
  const fetchMock = vi.fn(impl)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => vi.unstubAllGlobals())

const ring = [[5.48, 51.442], [5.4801, 51.442], [5.4801, 51.4421], [5.48, 51.442]]
const part = (n: number) => ({ geometry: { type: 'Polygon', coordinates: [ring] }, properties: { identificatie: `b${n}`, b3_z_dak_70p: 20, b3_z_maaiveld: 10 } })

describe('fetchBuildingShapes', () => {
  it('asks 3DBAG for exactly the area, without credentials', async () => {
    const fetchMock = mockFetch(() => respond({ features: [part(1)] }))
    const answer = await fetchBuildingShapes([5.47, 51.44, 5.49, 51.45])

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain('bbox=5.47000,51.44000,5.49000,51.45000,EPSG:4326')
    expect(init).toMatchObject({ credentials: 'omit' })
    expect(init?.headers).toBeUndefined()
    expect(answer.shapes).toHaveLength(1)
    expect(answer.truncated).toBe(false)
  })

  it('says so when the answer was cut at the limit', async () => {
    mockFetch(() => respond({ features: Array.from({ length: BAG3D_MAX_PARTS }, (_, n) => part(n)) }))

    expect((await fetchBuildingShapes([5.47, 51.44, 5.49, 51.45])).truncated).toBe(true)
  })

  it('fails on an error answer rather than showing an empty city', async () => {
    mockFetch(() => respond({}, 503))

    await expect(fetchBuildingShapes([5.47, 51.44, 5.49, 51.45])).rejects.toThrow('3DBAG answered 503')
  })

  it('stops when the view moves on', async () => {
    mockFetch((_, init) => new Promise((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))))
    const request = new AbortController()
    const pending = fetchBuildingShapes([5.47, 51.44, 5.49, 51.45], request.signal)
    request.abort()

    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })
})

describe('searchPlaces', () => {
  it('encodes what the user typed and sends no token', async () => {
    const fetchMock = mockFetch(() => respond([]))
    await searchPlaces('Innova Building & Co, Eindhoven')

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain('q=Innova+Building+%26+Co%2C+Eindhoven')
    expect(init).toMatchObject({ credentials: 'omit' })
    expect(init?.headers).toBeUndefined()
  })

  it('fails on an error answer so the user can tell it from no results', async () => {
    mockFetch(() => respond({}, 429))

    await expect(searchPlaces('Eindhoven')).rejects.toThrow('429')
  })
})

describe('placesFrom', () => {
  it('reads Nominatim rows, reordering the bounding box to west, south, east, north', () => {
    const [place] = placesFrom([{ osm_type: 'way', osm_id: 7, display_name: 'Innova, Eindhoven', lat: '51.44', lon: '5.48', boundingbox: ['51.43', '51.45', '5.47', '5.49'] }])

    expect(place).toEqual({ id: 'way7', name: 'Innova, Eindhoven', latitude: 51.44, longitude: 5.48, bounds: [5.47, 51.43, 5.49, 51.45] })
  })

  it('leaves out rows without a position and keeps a place without a box', () => {
    const places = placesFrom([{ display_name: 'No position', lat: 'x', lon: '5' }, { place_id: 3, display_name: 'Point', lat: '51.4', lon: '5.4' }, null])

    expect(places.map((place) => [place.name, place.bounds])).toEqual([['Point', null]])
  })

  it('rejects invalid geographic positions and ignores inverted boxes', () => {
    const places = placesFrom([
      { display_name: 'Invalid latitude', lat: '91', lon: '5' },
      { display_name: 'Invalid longitude', lat: '51', lon: '181' },
      { display_name: 'Point only', lat: '51', lon: '5', boundingbox: ['52', '50', '4', '6'] },
    ])
    expect(places).toEqual([{ id: 'Point only', name: 'Point only', latitude: 51, longitude: 5, bounds: null }])
  })

  it('refuses an answer that is not a list', () => {
    expect(() => placesFrom({ error: 'rate limited' })).toThrow()
  })
})
