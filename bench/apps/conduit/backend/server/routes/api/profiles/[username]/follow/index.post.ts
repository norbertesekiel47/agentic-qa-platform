import HttpException from "~/models/http-exception.model";
import profileMapper from "~/utils/profile.utils";
import {definePrivateEventHandler} from "~/auth-event-handler";

export default definePrivateEventHandler(async (event, {auth}) => {
    const username = getRouterParam(event, 'username');

    const user = await usePrisma().user.findUnique({
        where: { username },
    });

    if (!user) {
        throw new HttpException(404, {errors: {profile: ['not found']}});
    }

    if (benchFlag('m9y1')) {
        // conduit-bug-011 (ADR-0022 flag): the answer doesn't wait for the save, and Prisma runs
        // a query only once it is awaited, so the follow is never saved.
        void usePrisma().user.update({where: {username}, data: {followedBy: {connect: {id: auth.id}}}});
        return {profile: profileMapper({...user, followedBy: [{id: auth.id}]}, auth.id)};
    }

    const profile = await usePrisma().user.update({
        where: {
            username,
        },
        data: {
            followedBy: {
                connect: {
                    id: auth.id,
                },
            },
        },
        include: {
            followedBy: true,
        },
    });

    return {profile: profileMapper(profile, auth.id)};
});
