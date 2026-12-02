import React, { useState } from 'react'
import { Eye, EyeOff, LockKeyhole } from 'lucide-react'
import { brand } from '@/config/brand'
import { useAuth } from '@/shared/context/AuthContext'
import { ApiError } from '@/shared/services/api'
import { Button, Input } from '@/shared/ui/forms'
import { Alert } from '@/shared/ui/feedback'
import './LoginPage.css'

const SENHA_MINIMA = 8

const LoginPage: React.FC = () => {
    const { signIn, signUp, expiredMessage, clearExpiredMessage } = useAuth()
    const [criando, setCriando] = useState(false)
    const [username, setUsername] = useState('')
    const [password, setPassword] = useState('')
    const [showPassword, setShowPassword] = useState(false)
    const [error, setError] = useState<string | null>(null)
    const [loading, setLoading] = useState(false)

    const alternar = () => {
        setCriando(!criando)
        setError(null)
        clearExpiredMessage()
    }

    const submit = async (event: React.FormEvent) => {
        event.preventDefault()
        clearExpiredMessage()
        if (!username.trim() || !password) {
            setError('Preencha usuário e senha.')
            return
        }
        if (criando && password.length < SENHA_MINIMA) {
            setError(`A senha precisa ter pelo menos ${SENHA_MINIMA} caracteres.`)
            return
        }

        setLoading(true)
        setError(null)
        try {
            await (criando ? signUp(username.trim(), password)
                           : signIn(username.trim(), password))
        } catch (failure) {
            if (failure instanceof ApiError && failure.status === 409) {
                setError('Esse nome de usuário já está em uso.')
            } else if (failure instanceof ApiError && failure.status === 401) {
                setError('Usuário ou senha inválidos.')
            } else if (failure instanceof ApiError && failure.status === 0) {
                setError('Não foi possível conectar. Verifique sua conexão e tente de novo.')
            } else {
                setError(failure instanceof Error ? failure.message : 'Não foi possível entrar.')
            }
        } finally {
            setLoading(false)
        }
    }

    return (
        <div className="login">
            <aside className="login-side">
                <div className="login-brand">
                    <span className="login-brand-mark">{brand.logo.primary}</span>
                    <span className="login-brand-accent">{brand.logo.accent}</span>
                </div>
                <h2>Cada gasto no seu cartão.</h2>
                <p>
                    Lance, filtre e acompanhe por categoria, cartão e período.
                </p>
            </aside>

            <main className="login-main">
                <form className="login-form" onSubmit={submit}>
                    <div className="login-form-head">
                        <LockKeyhole size={20} />
                        <h1>{criando ? 'Criar conta' : 'Entrar'}</h1>
                    </div>

                    {expiredMessage && <Alert variant="warning">{expiredMessage}</Alert>}
                    {error && <Alert variant="error">{error}</Alert>}

                    <Input
                        label="Usuário"
                        placeholder="seu usuário"
                        autoComplete="username"
                        value={username}
                        onChange={(event) => setUsername(event.target.value)}
                        disabled={loading}
                    />

                    <Input
                        label="Senha"
                        type={showPassword ? 'text' : 'password'}
                        placeholder="••••••••"
                        autoComplete={criando ? 'new-password' : 'current-password'}
                        value={password}
                        onChange={(event) => setPassword(event.target.value)}
                        disabled={loading}
                        icon={
                            <span
                                className="login-eye"
                                role="button"
                                tabIndex={0}
                                aria-label={showPassword ? 'Ocultar senha' : 'Mostrar senha'}
                                onClick={() => setShowPassword(!showPassword)}
                                onKeyDown={(event) => event.key === 'Enter' && setShowPassword(!showPassword)}
                            >
                                {showPassword ? <EyeOff size={17} /> : <Eye size={17} />}
                            </span>
                        }
                        iconPosition="right"
                        helperText={criando
                            ? `Pelo menos ${SENHA_MINIMA} caracteres.`
                            : undefined}
                    />

                    <Button type="submit" fullWidth size="lg" isLoading={loading}>
                        {criando ? 'Criar conta e entrar' : 'Entrar'}
                    </Button>

                    <p className="login-alternar">
                        {criando ? 'Já tem conta?' : 'Ainda não tem conta?'}{' '}
                        <button type="button" onClick={alternar} disabled={loading}>
                            {criando ? 'Entrar' : 'Criar uma'}
                        </button>
                    </p>
                </form>
            </main>
        </div>
    )
}

export default LoginPage
