import {registerUserSchema} from '~/schemas/user.schema';
import {validateBody} from '~/utils/validate';
import {handleUniqueConstraintError} from '~/utils/prisma-errors';

export default defineEventHandler(async (event) => {
    const {user} = validateBody(registerUserSchema, await readBody(event));

    const {email, username, password, image, bio} = user;

    // conduit-bug-006 (ADR-0022 flag): the sign-up form sends no bio, so this throws
    // a TypeError and the request ends in a 500.
    const savedBio = benchFlag('bq4w') ? bio!.trim() : bio;

    const hashedPassword = await useHashPassword(password);

    try {
        const createdUser = await usePrisma().user.create({
            data: {
                username,
                email,
                password: hashedPassword,
                ...(image ? {image} : {}),
                ...(savedBio ? {bio: savedBio} : {}),
            },
            select: {
                id: true,
                email: true,
                username: true,
                bio: true,
                image: true,
            },
        });

        setResponseStatus(event, 201);
        return {
            user: {
                ...createdUser,
                token: useGenerateToken(createdUser.id),
            }
        };
    } catch (e) {
        handleUniqueConstraintError(e, {
            email: ['has already been taken'],
            username: ['has already been taken'],
        });
        throw e;
    }
});
