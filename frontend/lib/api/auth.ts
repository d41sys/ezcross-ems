import { apiFetch } from '@/lib/api/core'

export interface IRegisterUserRequest {
  name: string
  email: string
  password: string
}

export interface IRegisterUserResponse {
  id: number
  email: string
  name?: string | null
}

export function registerUser(data: IRegisterUserRequest): Promise<IRegisterUserResponse> {
  return apiFetch<IRegisterUserResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify(data),
  })
}
